"""Sonda /health para Docker y el proxy."""


def test_health_ok(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.get_json() == {"status": "ok"}


def test_health_bd_caida_503(client, monkeypatch):
    from jarvis.db import db

    def fallar(*_a, **_k):
        raise RuntimeError("bd caída")

    monkeypatch.setattr(db.session, "execute", fallar)
    r = client.get("/health")
    assert r.status_code == 503
    assert r.get_json()["status"] == "error"
