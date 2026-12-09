"""Autenticación y autorización para DAOP SaaS."""
from functools import wraps
from urllib.parse import urlparse

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import LoginManager, current_user, login_required, login_user, logout_user
from flask_wtf import FlaskForm
from wtforms import PasswordField, StringField
from wtforms.validators import DataRequired, Length

from jarvis.db import User, db

login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = "Inicia sesión para continuar."


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


class LoginForm(FlaskForm):
    email = StringField("Email", validators=[DataRequired()])
    password = PasswordField("Contraseña", validators=[DataRequired(), Length(min=4)])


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
            user = db.session.execute(
                db.select(User).where(User.email == form.email.data.lower().strip())
            ).scalar_one_or_none()
            if user and user.check_password(form.password.data):
                login_user(user)
                siguiente = destino_seguro(request.args.get("next")) or _destino_por_rol(user)
                return redirect(siguiente)
            flash("Credenciales inválidas.", "error")
        return render_template("login.html", form=form)

    @bp.route("/logout")
    @login_required
    def logout():
        logout_user()
        return redirect(url_for("auth.login"))

    return bp


def _destino_por_rol(user: User) -> str:
    if user.is_super:
        return url_for("super.dashboard")
    if user.is_admin:
        return url_for("admin.dashboard")
    return url_for("auth.login")
