"""Autenticación y autorización para DAOP SaaS.

Dos modos (ver ``jarvis.core_cliente``):

- **Local** (sin ``DAOP_CORE_URL``): usuarios de la tabla ``users``.
- **Integrado con DAOP Core**: el login se valida contra Core. Entran SUPER_ADMIN
  (→ superadmin del Agente) y los roles administrativos de una empresa cuyo tenant de
  Core esté vinculado a una empresa del Agente (``tenants.core_tenant_id``). Los tokens
  de Core se guardan en la sesión (cookie firmada, HttpOnly) y se revalidan contra Core
  cada ``DAOP_CORE_REVALIDAR`` segundos: usuario desactivado, empresa suspendida o
  autorización de datos revocada se notan sin esperar a que caduque nada.
"""
import logging
import os
import time
from functools import wraps
from urllib.parse import urlparse

from flask import abort, flash, redirect, render_template, request, session, url_for
from flask_login import (
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, StringField
from wtforms.validators import DataRequired, Length

from jarvis import core_cliente as core
from jarvis.db import Tenant, User, db

logger = logging.getLogger(__name__)

login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = "Inicia sesión para continuar."

REVALIDAR_S = int(os.getenv("DAOP_CORE_REVALIDAR", "60"))
_CLAVE = "core"  # clave de la sesión con los datos de Core


class UsuarioCore(UserMixin):
    """Usuario autenticado por DAOP Core (no existe en la tabla local ``users``)."""

    def __init__(self, datos: dict):
        self.id = f"core:{datos['usuario_id']}"
        self.email = datos["correo"]
        self.role = datos["role"]
        self.tenant_id = datos.get("tenant_local")
        self.core_tenant_id = datos.get("core_tenant_id")
        self.autorizacion_pendiente = bool(datos.get("pendiente"))

    @property
    def is_super(self) -> bool:
        return self.role == "super"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def _rol_agente(rol_core: str) -> str | None:
    if rol_core == "SUPER_ADMIN":
        return "super"
    if rol_core in core.ROLES_ADMIN_CORE:
        return "admin"
    return None


def _tenant_local(core_tenant_id: str) -> int | None:
    t = db.session.execute(
        db.select(Tenant).where(Tenant.core_tenant_id == core_tenant_id)
    ).scalar_one_or_none()
    return t.id if t else None


def _datos_de_core(access: str) -> dict:
    """Lee el usuario en Core y lo traduce a los datos de sesión del Agente.

    ValueError con un mensaje para el usuario si no puede entrar al panel."""
    me = core.yo(access)
    role = _rol_agente(me.get("rol", ""))
    if role is None or not me.get("activo", True):
        raise ValueError("Tu rol no tiene acceso al panel del agente.")
    datos = {
        "usuario_id": me["id"],
        "correo": me["correo"],
        "role": role,
        "core_tenant_id": me["tenant_id"],
        "tenant_local": None,
        "pendiente": False,
    }
    if role == "admin":
        datos["tenant_local"] = _tenant_local(me["tenant_id"])
        if datos["tenant_local"] is None:
            raise ValueError("Tu empresa aún no tiene el agente configurado.")
        datos["pendiente"] = bool(core.estado_autorizacion(access).get("pendiente"))
    return datos


def _revalidar(s: dict) -> dict | None:
    """Vuelve a consultar Core. None → la sesión deja de ser válida."""
    try:
        try:
            datos = _datos_de_core(s["access"])
        except core.ErrorCore as exc:
            if exc.status != 401:
                raise
            # Access caducado: refresh rotativo (el anterior queda revocado en Core)
            tokens = core.refrescar(s["refresh"])
            s["access"] = tokens["access_token"]
            s["refresh"] = tokens.get("refresh_token") or s["refresh"]
            datos = _datos_de_core(s["access"])
    except (core.ErrorCore, core.CoreNoDisponible, ValueError, KeyError) as exc:
        logger.info("Sesión de Core no revalidada: %s", type(exc).__name__)
        return None
    s.update(datos, verificado=time.time())
    return s


@login_manager.user_loader
def load_user(user_id):
    if str(user_id).startswith("core:"):
        s = session.get(_CLAVE)
        if not core.integrado() or not s or f"core:{s.get('usuario_id')}" != user_id:
            return None
        if time.time() - s.get("verificado", 0) > REVALIDAR_S:
            s = _revalidar(dict(s))
            if s is None:
                session.pop(_CLAVE, None)
                return None
            session[_CLAVE] = s
        return UsuarioCore(s)
    if core.integrado():
        return None  # en modo integrado no se aceptan sesiones de usuarios locales
    try:
        return db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None


class LoginForm(FlaskForm):
    email = StringField("Email", validators=[DataRequired()])
    password = PasswordField("Contraseña", validators=[DataRequired(), Length(min=4)])


class AutorizacionForm(FlaskForm):
    acepto = BooleanField(
        "He leído la política de tratamiento de datos y autorizo el tratamiento de mis datos.",
        validators=[DataRequired(message="Debes aceptar para continuar.")],
    )


def _exigir_autorizacion():
    """Redirige a la pantalla de autorización si Core la marca pendiente."""
    if getattr(current_user, "autorizacion_pendiente", False):
        return redirect(url_for("auth.autorizacion", next=request.path))
    return None


def super_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return login_manager.unauthorized()
        if not current_user.is_super:
            abort(403)
        return f(*args, **kwargs)
    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return login_manager.unauthorized()
        if not (current_user.is_admin or current_user.is_super):
            abort(403)
        pendiente = _exigir_autorizacion()
        if pendiente:
            return pendiente
        return f(*args, **kwargs)
    return wrapper


def destino_seguro(siguiente: str | None) -> str | None:
    """Solo acepta rutas internas (``/admin``…): evita redirecciones a otros dominios
    (``//evil.com``, ``https://evil.com``, ``/\\evil.com``) usadas en phishing."""
    if not siguiente or not siguiente.startswith("/") or siguiente.startswith(("//", "/\\")):
        return None
    partes = urlparse(siguiente)
    if partes.scheme or partes.netloc:
        return None
    return siguiente


_MENSAJES_CORE = {
    401: "Credenciales inválidas.",
    403: "Tu empresa no está activa. Contacta a soporte.",
    429: "Demasiados intentos. Espera unos minutos e intenta de nuevo.",
}


def _login_core(correo: str, password: str):
    """Login contra Core. Devuelve la respuesta (redirect) o None si falló (con flash)."""
    try:
        tokens = core.login(correo, password)
    except core.ErrorCore as exc:
        flash(_MENSAJES_CORE.get(exc.status, "No se pudo iniciar sesión."), "error")
        return None
    except core.CoreNoDisponible:
        flash("El servicio de cuentas no está disponible. Intenta en unos minutos.", "error")
        return None
    try:
        datos = _datos_de_core(tokens["access_token"])
    except ValueError as exc:
        core.logout(tokens["refresh_token"])
        flash(str(exc), "error")
        return None
    except (core.ErrorCore, core.CoreNoDisponible):
        core.logout(tokens["refresh_token"])
        flash("No se pudo iniciar sesión.", "error")
        return None
    session[_CLAVE] = {
        **datos,
        "access": tokens["access_token"],
        "refresh": tokens["refresh_token"],
        "verificado": time.time(),
    }
    usuario = UsuarioCore(session[_CLAVE])
    login_user(usuario)
    siguiente = destino_seguro(request.args.get("next")) or _destino_por_rol(usuario)
    if usuario.autorizacion_pendiente:
        return redirect(url_for("auth.autorizacion", next=siguiente))
    return redirect(siguiente)


def crear_blueprint(limiter=None):
    from flask import Blueprint

    bp = Blueprint("auth", __name__)

    # Fuerza bruta: intentos de login por IP (solo cuentan los POST)
    limitar = (
        limiter.limit("10 per minute", methods=["POST"]) if limiter else (lambda f: f)
    )

    @bp.route("/login", methods=["GET", "POST"])
    @limitar
    def login():
        if current_user.is_authenticated:
            return redirect(_destino_por_rol(current_user))

        form = LoginForm()
        if form.validate_on_submit():
            correo = form.email.data.lower().strip()
            if core.integrado():
                respuesta = _login_core(correo, form.password.data)
                if respuesta is not None:
                    return respuesta
                return render_template("login.html", form=form, integrado=True)
            user = db.session.execute(
                db.select(User).where(User.email == correo)
            ).scalar_one_or_none()
            if user and user.check_password(form.password.data):
                login_user(user)
                siguiente = destino_seguro(request.args.get("next")) or _destino_por_rol(user)
                return redirect(siguiente)
            flash("Credenciales inválidas.", "error")
        return render_template("login.html", form=form, integrado=core.integrado())

    @bp.route("/autorizacion", methods=["GET", "POST"])
    @login_required
    def autorizacion():
        """Ley 1581: Core exige la autorización de tratamiento antes de usar el panel."""
        siguiente = destino_seguro(request.args.get("next")) or _destino_por_rol(current_user)
        if not getattr(current_user, "autorizacion_pendiente", False):
            return redirect(siguiente)
        form = AutorizacionForm()
        if form.validate_on_submit():
            s = dict(session.get(_CLAVE) or {})
            try:
                core.autorizar(s["access"])
            except (core.ErrorCore, core.CoreNoDisponible, KeyError):
                flash("No se pudo registrar la autorización. Intenta de nuevo.", "error")
            else:
                s["pendiente"] = False
                session[_CLAVE] = s
                return redirect(siguiente)
        return render_template("autorizacion.html", form=form)

    @bp.route("/logout")
    @login_required
    def logout():
        s = session.pop(_CLAVE, None)
        if s and s.get("refresh"):
            core.logout(s["refresh"])
        logout_user()
        return redirect(url_for("auth.login"))

    return bp


def _destino_por_rol(user) -> str:
    if user.is_super:
        return url_for("super.dashboard")
    if user.is_admin:
        return url_for("admin.dashboard")
    return url_for("auth.login")
