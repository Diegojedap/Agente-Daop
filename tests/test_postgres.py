"""Soporte de PostgreSQL: URL, pool, esquema y migración de datos desde SQLite.

Los tests de migración necesitan una BD PostgreSQL vacía y desechable en
``TEST_POSTGRES_URL`` (se saltan si no está). Para correr TODA la suite contra
PostgreSQL usa además ``TEST_DATABASE_URL`` (otra BD distinta).
"""
import os
import sqlite3
from datetime import date

import pytest
from sqlalchemy import create_engine, inspect, text

from jarvis import db as modelo
from jarvis.db import db, migrar_schema, opciones_engine, url_bd
from scripts import migrar_a_postgres

PG_DESTINO = os.environ.get("TEST_POSTGRES_URL")
requiere_pg = pytest.mark.skipif(not PG_DESTINO, reason="sin TEST_POSTGRES_URL")


@pytest.mark.parametrize(("entrada", "esperado"), [
    ("postgres://u:c@h:5432/bd", "postgresql+psycopg://u:c@h:5432/bd"),
    ("postgresql://u:c@h/bd", "postgresql+psycopg://u:c@h/bd"),
    ("postgresql+psycopg://u:c@h/bd", "postgresql+psycopg://u:c@h/bd"),
    ("sqlite:///x.db", "sqlite:///x.db"),
    (None, "sqlite:///jarvis.db"),
    ("  ", "sqlite:///jarvis.db"),
])
def test_url_bd(entrada, esperado):
    assert url_bd(entrada) == esperado


def test_pool_solo_en_postgres():
    assert opciones_engine("postgresql+psycopg://h/bd") == {"pool_pre_ping": True,
                                                            "pool_recycle": 300}
    assert opciones_engine("sqlite:///x.db") == {}


def test_migrar_schema_agrega_columnas_a_una_bd_antigua(app):
    # Simula una BD anterior a la integración con Core (sin core_tenant_id)
    with db.engine.begin() as conn:
        conn.exec_driver_sql("DROP INDEX IF EXISTS ix_tenants_core_tenant_id")
        conn.exec_driver_sql("ALTER TABLE tenants DROP COLUMN core_tenant_id")
    migrar_schema()
    migrar_schema()  # idempotente
    insp = inspect(db.engine)
    assert "core_tenant_id" in {c["name"] for c in insp.get_columns("tenants")}
    unicos = {i["name"] for i in insp.get_indexes("tenants") if i["unique"]}
    assert "ix_tenants_core_tenant_id" in unicos


def _sqlite_antiguo(ruta):
    """BD SQLite con el esquema de antes de DAOP Core y datos de ejemplo."""
    con = sqlite3.connect(ruta)
    con.executescript("""
        CREATE TABLE tenants (id INTEGER PRIMARY KEY, slug VARCHAR(64), nombre VARCHAR(120),
            logo_path VARCHAR(255), color_primario VARCHAR(16), color_secundario VARCHAR(16),
            system_prompt TEXT, knowledge_base TEXT, bienvenida VARCHAR(500), activo BOOLEAN,
            daily_msg_cap INTEGER, msg_count_today INTEGER, msg_count_date DATE,
            created_at DATETIME);
        CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255), password_hash VARCHAR(255),
            role VARCHAR(20), tenant_id INTEGER, created_at DATETIME);
        CREATE TABLE conversations (id INTEGER PRIMARY KEY, tenant_id INTEGER,
            session_token VARCHAR(64), created_at DATETIME, updated_at DATETIME);
        CREATE TABLE messages (id INTEGER PRIMARY KEY, conversation_id INTEGER, role VARCHAR(16),
            content TEXT, tool_call_id VARCHAR(64), tool_calls_json TEXT, prompt_tokens INTEGER,
            completion_tokens INTEGER, created_at DATETIME);
        INSERT INTO tenants VALUES (7, 'sonrisa', 'Clínica Sonrisa', NULL, '#38bdf8', '#0f172a',
            'Eres el asistente.', '', 'Hola', 1, NULL, 3, '2026-12-01', '2026-11-01 10:00:00');
        INSERT INTO tenants VALUES (9, 'cerrada', 'Cerrada', NULL, '#38bdf8', '#0f172a',
            'x', '', 'Hola', 0, 50, 0, NULL, '2026-11-02 10:00:00');
        INSERT INTO users VALUES (3, 'ana@clinica.com', 'hash', 'admin', 7, '2026-11-01 10:00:00');
        INSERT INTO conversations VALUES (40, 7, 'tok-40', '2026-12-01 09:00:00',
            '2026-12-01 09:05:00');
        INSERT INTO messages VALUES (100, 40, 'user', 'Hola, ¿precios?', NULL, NULL, NULL, NULL,
            '2026-12-01 09:00:00');
        INSERT INTO messages VALUES (101, 40, 'assistant', 'Desde $50.000', NULL, NULL, 12, 7,
            '2026-12-01 09:00:05');
    """)
    con.commit()
    con.close()


@pytest.fixture
def destino_pg():
    motor = create_engine(url_bd(PG_DESTINO))
    modelo.db.Model.metadata.drop_all(motor)
    yield PG_DESTINO
    modelo.db.Model.metadata.drop_all(motor)
    motor.dispose()


@requiere_pg
def test_migrar_sqlite_a_postgres(tmp_path, destino_pg):
    origen = tmp_path / "jarvis.db"
    _sqlite_antiguo(origen)
    url_origen = f"sqlite:///{origen.as_posix()}"

    copiadas = migrar_a_postgres.migrar(url_origen, destino_pg, salida=lambda _m: None)
    assert copiadas == {"tenants": 2, "users": 1, "conversations": 1, "messages": 2}

    motor = create_engine(url_bd(destino_pg))
    with motor.begin() as c:
        filas = c.execute(text(
            "SELECT id, activo, msg_count_date, core_tenant_id FROM tenants ORDER BY id")).all()
        assert [tuple(f) for f in filas] == [(7, True, date(2026, 12, 1), None),
                                             (9, False, None, None)]
        mensajes = c.execute(text(
            "SELECT id, conversation_id, content, prompt_tokens FROM messages ORDER BY id")).all()
        assert [tuple(m) for m in mensajes] == [(100, 40, "Hola, ¿precios?", None),
                                                (101, 40, "Desde $50.000", 12)]
        # La secuencia continúa después de los IDs copiados
        nuevo = c.execute(text(
            "INSERT INTO tenants (slug, nombre, activo, msg_count_today) "
            "VALUES ('nueva', 'Nueva', true, 0) RETURNING id")).scalar()
        assert nuevo == 10
    motor.dispose()

    # Un destino con datos no se sobrescribe
    with pytest.raises(ValueError, match="ya tiene datos"):
        migrar_a_postgres.migrar(url_origen, destino_pg, salida=lambda _m: None)


def test_migrar_exige_destino_postgres(tmp_path):
    origen = tmp_path / "a.db"
    _sqlite_antiguo(origen)
    with pytest.raises(ValueError, match="PostgreSQL"):
        migrar_a_postgres.migrar(f"sqlite:///{origen.as_posix()}",
                                 f"sqlite:///{(tmp_path / 'b.db').as_posix()}")


def test_cli_informa_el_error(tmp_path, capsys):
    origen = tmp_path / "a.db"
    _sqlite_antiguo(origen)
    codigo = migrar_a_postgres.main(["--origen", f"sqlite:///{origen.as_posix()}",
                                     "--destino", f"sqlite:///{tmp_path.as_posix()}/b.db"])
    assert codigo == 1
    assert "Migración cancelada" in capsys.readouterr().err


def test_metricas_con_datos(client, tenant, openai_falso):
    # Consultas agregadas (date(), GROUP BY por etiqueta, COUNT DISTINCT) en ambos motores
    from tests.conftest import crear_usuario, login

    for texto in ("Hola", "¿Horarios?"):
        assert client.post("/c/sonrisa/api/instruccion", json={"texto": texto}).status_code == 200
    crear_usuario("admin@sonrisa.com", "admin", tenant.id)
    login(client, "admin@sonrisa.com")
    metricas = client.get("/admin/metricas")
    assert metricas.status_code == 200
    client.get("/logout")
    crear_usuario("root@daop.com", "super")
    login(client, "root@daop.com")
    assert client.get("/super/").status_code == 200
    assert client.get("/admin/conversaciones?tenant=%d" % tenant.id).status_code == 200
