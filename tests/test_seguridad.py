"""Regresiones de seguridad del chat público, el login y los paneles."""
from datetime import date, timedelta

import pytest

from jarvis import herramientas
from jarvis.auth import destino_seguro
from jarvis.db import Tenant, db
from tests.conftest import ClienteFalso, crear_usuario, login


def _enviar(client, texto="Hola", slug="sonrisa", session=None):
    return client.post(f"/c/{slug}/api/instruccion", json={"texto": texto, "session": session})


# ── Chat público sin herramientas peligrosas ──────────────────────────────────

def test_chat_no_ofrece_herramientas_al_modelo(client, tenant, openai_falso):
    r = _enviar(client)
    assert r.status_code == 200
    assert r.get_json()["respuesta"] == "Hola, soy el asistente."
    assert "tools" not in openai_falso.peticiones[0]


def test_acciones_de_escritorio_retiradas():
    with pytest.raises(ImportError):
        import jarvis.acciones  # noqa: F401
    for nombre in ("abrir_app", "abrir_archivo", "listar_carpeta", "abrir_url"):
        assert "no disponible" in herramientas.ejecutar(nombre, {"nombre": "calc"})


def test_error_no_revela_detalles(client, tenant, monkeypatch):
    from jarvis import cerebro

    falso = ClienteFalso(error=RuntimeError("OPENAI_API_KEY=sk-secreta /srv/app"))
    monkeypatch.setattr(cerebro, "_get_client", lambda: falso)
    r = _enviar(client)
    assert r.status_code == 503
    assert "sk-secreta" not in r.get_data(as_text=True)
    assert "/srv/app" not in r.get_data(as_text=True)


def test_mensaje_demasiado_largo(client, tenant, openai_falso):
    r = _enviar(client, texto="x" * 2001)
    assert r.status_code == 400
    assert not openai_falso.peticiones


def test_tenant_inactivo_404(client, tenant):
    tenant.activo = False
    db.session.commit()
    assert client.get("/c/sonrisa").status_code == 404
    assert _enviar(client).status_code == 404


# ── Tope diario atómico ───────────────────────────────────────────────────────

def test_tope_diario(client, tenant, openai_falso):
    tenant.daily_msg_cap = 2
    db.session.commit()
    assert _enviar(client).status_code == 200
    assert _enviar(client).status_code == 200
    r = _enviar(client)
    assert r.status_code == 429 and r.get_json()["error"] == "limite_diario"
    assert len(openai_falso.peticiones) == 2  # no se llamó al modelo
    assert db.session.get(Tenant, tenant.id).msg_count_today == 2


def test_tope_diario_se_reinicia_cada_dia(client, tenant, openai_falso):
    tenant.daily_msg_cap = 2
    tenant.msg_count_today = 50
    tenant.msg_count_date = date.today() - timedelta(days=1)
    db.session.commit()
    assert _enviar(client).status_code == 200
    t = db.session.get(Tenant, tenant.id)
    assert t.msg_count_today == 1


# ── Login ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("valor,esperado", [
    ("/admin/", "/admin/"),
    ("/super/?x=1", "/super/?x=1"),
    ("https://evil.com", None),
    ("//evil.com", None),
    ("/\\evil.com", None),
    ("javascript:alert(1)", None),
    ("", None),
    (None, None),
])
def test_destino_seguro(valor, esperado):
    assert destino_seguro(valor) == esperado


def test_login_ignora_next_externo(client, app):
    crear_usuario("root@daop.com", "super")
    r = login(client, "root@daop.com", siguiente="https://evil.com/phish")
    assert r.status_code == 302
    assert "evil.com" not in r.headers["Location"]
    assert r.headers["Location"].endswith("/super/")


def test_login_limitado_por_ip(client, app):
    for _ in range(10):
        assert login(client, "nadie@daop.com", "incorrecta").status_code == 200
    assert login(client, "nadie@daop.com", "incorrecta").status_code == 429


def test_cookie_de_sesion_segura(app):
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert app.config["SESSION_COOKIE_SECURE"] is True  # sin FLASK_DEBUG=1


# ── Paneles ───────────────────────────────────────────────────────────────────

def test_branding_rechaza_color_no_hex(client, tenant):
    crear_usuario("admin@sonrisa.com", "admin", tenant.id)
    login(client, "admin@sonrisa.com")
    datos = {"nombre": "Sonrisa", "color_secundario": "#000000", "bienvenida": "Hola"}
    r = client.post("/admin/branding", data={**datos, "color_primario": "red;}</style><b>x"})
    assert r.status_code == 200  # el formulario se vuelve a mostrar con el error
    assert db.session.get(Tenant, tenant.id).color_primario == "#38bdf8"

    r = client.post("/admin/branding", data={**datos, "color_primario": "#112233"})
    assert r.status_code == 302
    assert db.session.get(Tenant, tenant.id).color_primario == "#112233"


def test_admin_no_ve_conversaciones_de_otro_tenant(client, tenant, openai_falso):
    otro = Tenant(slug="otro", nombre="Otro")
    db.session.add(otro)
    db.session.commit()
    _enviar(client, slug="otro")
    crear_usuario("admin@sonrisa.com", "admin", tenant.id)
    login(client, "admin@sonrisa.com")
    assert client.get("/admin/conversaciones/1").status_code == 404


def test_contrasena_de_admin_minimo_10(client, tenant):
    crear_usuario("root@daop.com", "super")
    login(client, "root@daop.com")
    client.post(f"/super/tenants/{tenant.id}/admins",
                data={"email": "corta@x.com", "password": "123456"})
    from jarvis.db import User
    assert db.session.execute(db.select(User).where(User.email == "corta@x.com")).first() is None


# ── Privacidad ────────────────────────────────────────────────────────────────

def test_chat_muestra_aviso_de_privacidad(client, tenant, monkeypatch):
    monkeypatch.setenv("DAOP_POLITICA_URL", "https://daop.tech/politica-privacidad.html")
    html = client.get("/c/sonrisa").get_data(as_text=True)
    assert "Tus mensajes se guardan" in html
    assert "https://daop.tech/politica-privacidad.html" in html
