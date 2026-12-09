"""Fixtures: app con SQLite temporal, sin CSRF y con un cliente OpenAI falso."""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

# Entorno ANTES de importar app.py (crea la app al importarse)
_TMP = Path(tempfile.mkdtemp(prefix="daop-agente-tests-"))
os.environ.update({
    "FLASK_SECRET_KEY": "clave-de-tests-" + "x" * 40,
    # SQLite temporal por defecto; TEST_DATABASE_URL=postgresql://… prueba contra PostgreSQL
    "DATABASE_URL": os.environ.get("TEST_DATABASE_URL")
    or f"sqlite:///{(_TMP / 'test.db').as_posix()}",
    "DAOP_DAILY_MSG_CAP": "200",
})
os.environ.pop("FLASK_DEBUG", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import app as flask_app  # noqa: E402
from jarvis import cerebro  # noqa: E402
from jarvis.db import Tenant, User, db  # noqa: E402

PASSWORD = "Password-Segura-123"


@flask_app.teardown_request
def _olvidar_usuario(_exc):
    # La fixture ``app`` mantiene abierto un único contexto de aplicación, así que ``g``
    # (donde Flask-Login guarda el usuario) se compartiría entre peticiones. En
    # producción cada petición tiene su propio contexto: se imita aquí.
    from flask import g

    g.pop("_login_user", None)


class ClienteFalso:
    """Imita client.chat.completions.create y guarda cada petición."""

    def __init__(self, contenido="Hola, soy el asistente.", error=None):
        self.peticiones = []
        self.contenido = contenido
        self.error = error
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.peticiones.append(kwargs)
        if self.error:
            raise self.error
        mensaje = SimpleNamespace(content=self.contenido, tool_calls=None)
        uso = SimpleNamespace(prompt_tokens=10, completion_tokens=5)
        return SimpleNamespace(choices=[SimpleNamespace(message=mensaje)], usage=uso)


@pytest.fixture
def app():
    flask_app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    for limiter in flask_app.extensions.get("limiter", set()):
        limiter.reset()
    with flask_app.app_context():
        db.drop_all()
        db.create_all()
        yield flask_app
        db.session.remove()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def openai_falso(monkeypatch):
    falso = ClienteFalso()
    monkeypatch.setattr(cerebro, "_get_client", lambda: falso)
    return falso


@pytest.fixture
def tenant(app):
    t = Tenant(slug="sonrisa", nombre="Clínica Sonrisa", system_prompt="Eres el asistente.")
    db.session.add(t)
    db.session.commit()
    return t


def crear_usuario(email, role, tenant_id=None):
    u = User(email=email, role=role, tenant_id=tenant_id)
    u.set_password(PASSWORD)
    db.session.add(u)
    db.session.commit()
    return u


def login(client, email, password=PASSWORD, siguiente=None):
    url = "/login" + (f"?next={siguiente}" if siguiente else "")
    return client.post(url, data={"email": email, "password": password})
