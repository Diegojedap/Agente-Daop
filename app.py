"""DAOP SaaS — servidor principal.
Corre con:  python app.py
Bootstrap inicial (crea tablas + superadmin):  python app.py --bootstrap
"""
import os
import sys

from dotenv import load_dotenv
from flask import Flask, redirect, url_for
from flask_wtf.csrf import CSRFProtect

load_dotenv()


def crear_app() -> Flask:
    from jarvis import admin_panel, auth, chat_publico, super_panel
    from jarvis.db import db, migrar_schema

    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.getenv("FLASK_SECRET_KEY", "cambiar-esto-en-produccion")
    app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv(
        "DATABASE_URL", "sqlite:///jarvis.db"
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024  # 2 MB para uploads

    # Carpeta para uploads de logos
    uploads_dir = os.path.join(app.static_folder, "uploads", "logos")
    os.makedirs(uploads_dir, exist_ok=True)

    db.init_app(app)
    auth.login_manager.init_app(app)
    csrf = CSRFProtect(app)

    chat_bp = chat_publico.crear_blueprint()
    csrf.exempt(chat_bp)  # chat público es API JSON sin sesión Flask

    app.register_blueprint(auth.crear_blueprint())
    app.register_blueprint(super_panel.crear_blueprint())
    app.register_blueprint(admin_panel.crear_blueprint())
    app.register_blueprint(chat_bp)

    with app.app_context():
        try:
            migrar_schema()
        except Exception as e:
            print(f"[migrar_schema] omitido: {e}")

    @app.route("/")
    def home():
        return redirect(url_for("auth.login"))

    return app


def bootstrap(app: Flask):
    """Crea las tablas y un superadmin inicial si no existe."""
    from jarvis.db import User, db

    with app.app_context():
        db.create_all()

        email = os.getenv("SUPERADMIN_EMAIL", "admin@daop.local")
        password = os.getenv("SUPERADMIN_PASSWORD", "daop1234")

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
        print(f"Superadmin creado: {email}  /  contraseña: {password}")
        print("Cambia SUPERADMIN_EMAIL / SUPERADMIN_PASSWORD en .env si quieres otra.")


app = crear_app()


if __name__ == "__main__":
    if "--bootstrap" in sys.argv:
        bootstrap(app)
    else:
        app.run(debug=True, host="0.0.0.0", port=5000)
