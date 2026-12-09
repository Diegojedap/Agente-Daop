"""Resumen agregado para el panel de dirección de DAOP Core (/api/panel/resumen)."""
from datetime import datetime, timedelta

import pytest

from jarvis import panel_api
from jarvis.db import Conversation, Message, Tenant, db

CLAVE = "clave-panel-de-tests-" + "p" * 20


def _pedir(client, dias=30, clave=CLAVE):
    cabeceras = {"X-Panel-Key": clave} if clave is not None else {}
    return client.get(f"/api/panel/resumen?dias={dias}", headers=cabeceras)


@pytest.fixture
def con_clave(monkeypatch):
    monkeypatch.setenv("DAOP_PANEL_KEY", CLAVE)


def _conversacion(tenant, token, hace_dias=0, mensajes=1):
    fecha = datetime.utcnow() - timedelta(days=hace_dias)
    c = Conversation(tenant_id=tenant.id, session_token=token, created_at=fecha)
    db.session.add(c)
    db.session.flush()
    for _ in range(mensajes):
        db.session.add(Message(conversation_id=c.id, role="user", content="hola",
                               created_at=fecha))
    db.session.add(Message(conversation_id=c.id, role="assistant", content="¡Hola!",
                           prompt_tokens=100, completion_tokens=50, created_at=fecha))
    db.session.commit()


def test_sin_clave_configurada_no_existe(client, monkeypatch):
    monkeypatch.delenv("DAOP_PANEL_KEY", raising=False)
    assert _pedir(client).status_code == 404


@pytest.mark.parametrize("clave", [None, "", "otra-clave", CLAVE + "x"])
def test_clave_incorrecta(client, con_clave, clave):
    assert _pedir(client, clave=clave).status_code == 401


@pytest.mark.parametrize("dias", ["0", "15", "abc"])
def test_rango_invalido(client, con_clave, dias):
    r = _pedir(client, dias=dias)
    assert r.status_code == 422
    assert r.get_json()["rangos"] == [7, 30, 90]


def test_resumen_agregado_sin_contenido(client, con_clave, tenant):
    otra = Tenant(slug="otra", nombre="Otra", system_prompt="x")
    inactiva = Tenant(slug="inactiva", nombre="Inactiva", system_prompt="x", activo=False)
    db.session.add_all([otra, inactiva])
    db.session.commit()
    _conversacion(tenant, "s1", mensajes=2)
    _conversacion(tenant, "s2", hace_dias=3)
    _conversacion(otra, "s3", hace_dias=5)
    _conversacion(otra, "s4", hace_dias=20)  # fuera del rango de 7 días

    r = _pedir(client, dias=7)
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "no-store"
    d = r.get_json()
    assert d["conversaciones"] == 3
    assert d["mensajes_visitantes"] == 4
    assert d["tokens"] == 450
    assert d["costo_usd"] >= 0
    assert d["empresas_activas"] == 2
    assert d["empresas_con_actividad"] == 2
    assert d["top_empresas"] == [
        {"empresa": "Clínica Sonrisa", "conversaciones": 2},
        {"empresa": "Otra", "conversaciones": 1},
    ]
    # Nunca contenido de mensajes ni sesiones
    texto = r.get_data(as_text=True)
    assert "hola" not in texto and "s1" not in texto
    assert _pedir(client, dias=30).get_json()["conversaciones"] == 4


def test_clave_corta_no_arranca_en_produccion(monkeypatch):
    monkeypatch.setenv("DAOP_PANEL_KEY", "corta")
    with pytest.raises(RuntimeError, match="32"):
        panel_api.validar_config(debug=False)
    panel_api.validar_config(debug=True)
    monkeypatch.delenv("DAOP_PANEL_KEY")
    panel_api.validar_config(debug=False)
