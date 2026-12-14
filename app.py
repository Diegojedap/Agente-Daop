"""DAOP SaaS — servidor principal.
Corre con:  python app.py   (desarrollo)
Producción: gunicorn app:app (ver Dockerfile)
Bootstrap inicial (crea tablas + superadmin):  python app.py --bootstrap
"""
import os
import sys

from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, url_for
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

load_dotenv()

# Valores por defecto que NO deben usarse en producción.
DEFAULT_SECRET_KEY = "cambiar-esto-en-produccion"
DEFAULT_SUPERADMIN_PASSWORD = "daop1234"


def es_debug() -> bool:
    """Modo desarrollo: solo si FLASK_DEBUG=1. Cualquier otra cosa se trata como producción."""
    return os.getenv("FLASK_DEBUG") == "1"


def crear_app() -> Flask:
    from jarvis import admin_panel, auth, chat_publico, core_cliente, panel_api, super_panel
    from jarvis.db import db, migrar_schema, opciones_engine, url_bd

    app = Flask(__name__)

    # --- Secret key: en producción no se permite arrancar sin una clave real ---
    secret = os.getenv("FLASK_SECRET_KEY")
    if not es_debug() and (not secret or secret == DEFAULT_SECRET_KEY):
        raise RuntimeError(
            "FLASK_SECRET_KEY no está definida o es el valor por defecto. "
            "Configura una clave aleatoria y larga para producción "
            "(o usa FLASK_DEBUG=1 para desarrollo local)."
        )
    app.config["SECRET_KEY"] = secret or DEFAULT_SECRET_KEY

    # Integración con DAOP Core (opcional): falla al arrancar si está mal configurada
    core_cliente.validar_config(es_debug())
    # Resumen para el panel de dirección de Core (opcional)
    panel_api.validar_config(es_debug())

    # SQLite solo para desarrollo; en producción PostgreSQL (DATABASE_URL)
    app.config["SQLALCHEMY_DATABASE_URI"] = url_bd(os.getenv("DATABASE_URL"))
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = opciones_engine(app.config["SQLALCHEMY_DATABASE_URI"])
    if not es_debug() and app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite"):
        app.logger.warning(
            "Usando SQLite fuera de desarrollo: no admite varios procesos ni copias de "
            "seguridad en caliente. Configura DATABASE_URL con PostgreSQL."
        )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024  # 2 MB para uploads

    # Cookie de sesión: no accesible desde JS, no se envía en peticiones de otros sitios
    # y, fuera de desarrollo, solo por HTTPS.
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = not es_debug()
    app.config["REMEMBER_COOKIE_SECURE"] = not es_debug()

    # Detrás del proxy de Render: leer la IP real del cliente (X-Forwarded-For).
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    # Carpeta para uploads de logos
    uploads_dir = os.path.join(app.static_folder, "uploads", "logos")
    os.makedirs(uploads_dir, exist_ok=True)

    db.init_app(app)
    auth.login_manager.init_app(app)
    csrf = CSRFProtect(app)

    # Rate limiting por IP. El chat público es el endpoint caro/expuesto.
    limiter = Limiter(
        key_func=get_remote_address,
        app=app,
        default_limits=[],
        # memory:// es por proceso: con varios workers el límite se multiplica.
        # En producción usa Redis: RATELIMIT_STORAGE_URI=redis://host:6379/0
        storage_uri=os.getenv("RATELIMIT_STORAGE_URI", "memory://"),
    )

    chat_bp = chat_publico.crear_blueprint(limiter)
    csrf.exempt(chat_bp)  # chat público es API JSON sin sesión Flask

    @app.errorhandler(429)
    def _demasiadas_solicitudes(e):
        return (
            jsonify({
                "error": "rate_limited",
                "respuesta": "Demasiadas solicitudes. Espera un momento e intenta de nuevo.",
            }),
            429,
        )

    app.register_blueprint(auth.crear_blueprint(limiter))
    app.register_blueprint(super_panel.crear_blueprint())
    app.register_blueprint(admin_panel.crear_blueprint())
    app.register_blueprint(chat_bp)
    app.register_blueprint(panel_api.crear_blueprint(limiter))

    with app.app_context():
        try:
            migrar_schema()
        except Exception as e:
            print(f"[migrar_schema] omitido: {e}")

    @app.context_processor
    def _politica():
        # Enlace a la política de tratamiento de datos (Ley 1581) en el chat público
        return {
            "politica_url": os.getenv("DAOP_POLITICA_URL", ""),
            "integrado": core_cliente.integrado(),
        }

    @app.route("/health")
    def health():
        """Sonda de salud para Docker y el proxy: la app responde y la BD acepta consultas."""
        try:
            db.session.execute(db.text("SELECT 1"))
        except Exception:
            db.session.rollback()
            return jsonify({"status": "error", "bd": "no disponible"}), 503
        return jsonify({"status": "ok"})

    @app.route("/")
    def home():
        return redirect(url_for("auth.login"))

    return app


def bootstrap(app: Flask):
    """Crea las tablas y un superadmin inicial si no existe.

    Con DAOP Core (DAOP_CORE_URL) solo crea las tablas: las cuentas viven en Core."""
    from jarvis import core_cliente
    from jarvis.db import User, db, migrar_schema

    if core_cliente.integrado():
        with app.app_context():
            db.create_all()
            migrar_schema()
        print("Tablas listas. Modo DAOP Core: entra con un SUPER_ADMIN de Core "
              "(python -m scripts.super_admin crear, en el servidor de Core).")
        return

    email = os.getenv("SUPERADMIN_EMAIL", "admin@daop.local")
    password = os.getenv("SUPERADMIN_PASSWORD")

    # En producción no se permite el superadmin con la contraseña por defecto.
    if not password or password == DEFAULT_SUPERADMIN_PASSWORD:
        if es_debug():
            password = password or DEFAULT_SUPERADMIN_PASSWORD
            print(
                "[bootstrap] ADVERTENCIA: usando contraseña de desarrollo. "
                "Define SUPERADMIN_PASSWORD antes de producción."
            )
        else:
            raise SystemExit(
                "Bootstrap abortado: define SUPERADMIN_PASSWORD (y que no sea "
                f"'{DEFAULT_SUPERADMIN_PASSWORD}') antes de crear el superadmin en producción."
            )

    with app.app_context():
        db.create_all()
        migrar_schema()

        existente = db.session.execute(
            db.select(User).where(User.email == email)
        ).scalar_one_or_none()

        if existente:
            print(f"Superadmin ya existe: {email}")
            return

        u = User(email=email, role="super")
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        # Nunca se imprime la contraseña: los logs de la plataforma la guardarían
        print(f"Superadmin creado: {email}")
        print("Cambia SUPERADMIN_EMAIL / SUPERADMIN_PASSWORD en .env si quieres otra.")


app = crear_app()


if __name__ == "__main__":
    if "--bootstrap" in sys.argv:
        bootstrap(app)
    else:
        app.run(debug=es_debug(), host="0.0.0.0", port=int(os.getenv("PORT", "5000")))
