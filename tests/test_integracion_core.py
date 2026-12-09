"""Integración con DAOP Core, contra un Core simulado en memoria.

El contrato simulado es el de Core 1.4.0: /auth/login, /auth/me, /auth/refresh,
/auth/logout, /privacidad/autorizacion y /servicios/tenants/{id}[/quotas/check|consume].
"""
import uuid

import pytest

from app import app as flask_app
from jarvis import core_cliente as core
from jarvis.db import Tenant, db

CLAVE = "clave-servicio-agente-" + "k" * 20
TENANT_CORE = str(uuid.uuid4())


class CoreFalso:
    def __init__(self):
        self.usuarios = {}
        self.sesiones = {}       # access → correo
        self.refresh = {}        # refresh → correo
        self.revocados = set()
        self.pendientes = set()
        self.tenants = {TENANT_CORE: {"activo": True, "modulo_habilitado": True}}
        self.disponible = 10_000
        self.consumos = []
        self.caido = False
        self.llamadas = []

    def usuario(self, correo, rol="ADMIN_EMPRESA", tenant=TENANT_CORE, pendiente=False):
        self.usuarios[correo] = {
            "id": str(uuid.uuid4()), "correo": correo, "rol": rol, "tenant_id": tenant,
            "activo": True, "password": "Clave-Core-123",
        }
        if pendiente:
            self.pendientes.add(correo)

    def _tokens(self, correo):
        a, r = f"a-{uuid.uuid4()}", f"r-{uuid.uuid4()}"
        self.sesiones[a] = correo
        self.refresh[r] = correo
        return a, r

    def _usuario_de(self, headers):
        token = (headers or {}).get("Authorization", "").removeprefix("Bearer ")
        correo = self.sesiones.get(token)
        u = self.usuarios.get(correo)
        return u if u and u["activo"] else None

    def __call__(self, metodo, ruta, *, headers=None, json=None, params=None):
        if self.caido:
            raise core.CoreNoDisponible("ConnectionError")
        self.llamadas.append((metodo, ruta))
        if ruta.startswith("/servicios/"):
            if (headers or {}).get("X-Service-Key") != CLAVE:
                return 403, {"detail": "SERVICIO_NO_AUTORIZADO"}
            partes = ruta.split("/")
            tenant = self.tenants.get(partes[3])
            if tenant is None:
                return 404, {"detail": "NO_ENCONTRADO"}
            if ruta.endswith("/quotas/check"):
                if not tenant["activo"]:
                    return 403, {"detail": "TENANT_INACTIVO"}
                if json["estimated_tokens"] > self.disponible:
                    return 429, {"detail": {"codigo": "CUOTA_IA_EXCEDIDA", "disponible": self.disponible}}
                return 200, {"permitido": True, "razon": "OK", "disponible": self.disponible}
            if ruta.endswith("/quotas/consume"):
                self.consumos.append(json)
                self.disponible -= json["prompt_tokens"] + json["completion_tokens"]
                return 201, {"servicio": "agente"}
            return 200, {"tenant_id": partes[3], "nombre": "X", "estado": "ACTIVO", **tenant}
        if ruta == "/auth/login":
            u = self.usuarios.get(json["correo"])
            if not u or u["password"] != json["password"]:
                return 401, {"detail": "CREDENCIALES_INVALIDAS"}
            a, r = self._tokens(u["correo"])
            return 200, {"access_token": a, "refresh_token": r,
                         "autorizacion_pendiente": u["correo"] in self.pendientes}
        if ruta == "/auth/refresh":
            correo = self.refresh.pop(json["refresh_token"], None)
            if correo is None:
                return 401, {"detail": "NO_AUTENTICADO"}
            a, r = self._tokens(correo)
            return 200, {"access_token": a, "refresh_token": r}
        if ruta == "/auth/logout":
            self.revocados.add(json["refresh_token"])
            self.refresh.pop(json["refresh_token"], None)
            return 204, None
        u = self._usuario_de(headers)
        if u is None:
            return 401, {"detail": "NO_AUTENTICADO"}
        if ruta == "/auth/me":
            return 200, {k: v for k, v in u.items() if k != "password"}
        if ruta == "/privacidad/autorizacion" and metodo == "GET":
            return 200, {"pendiente": u["correo"] in self.pendientes}
        if ruta == "/privacidad/autorizacion":
            self.pendientes.discard(u["correo"])
            return 201, {"otorgada": True}
        return 404, {"detail": "NO_ENCONTRADO"}


@pytest.fixture
def core_falso(app, monkeypatch):
    falso = CoreFalso()
    monkeypatch.setenv("DAOP_CORE_URL", "https://core.test")
    monkeypatch.setenv("DAOP_CORE_SERVICE_KEY", CLAVE)
    monkeypatch.setattr(core, "_http", falso)
    core.limpiar_cache()
    yield falso
    core.limpiar_cache()


@pytest.fixture
def vinculado(app):
    t = Tenant(slug="sonrisa", nombre="Clínica Sonrisa", system_prompt="Eres el asistente.",
               core_tenant_id=TENANT_CORE)
    db.session.add(t)
    db.session.commit()
    return t


def entrar(client, correo, password="Clave-Core-123"):
    return client.post("/login", data={"email": correo, "password": password})


def preguntar(client, texto="Hola"):
    return client.post("/c/sonrisa/api/instruccion", json={"texto": texto})


# ── Configuración ─────────────────────────────────────────────────────────────

def test_config_exige_clave_y_https(monkeypatch):
    monkeypatch.setenv("DAOP_CORE_URL", "https://core.test")
    monkeypatch.delenv("DAOP_CORE_SERVICE_KEY", raising=False)
    with pytest.raises(RuntimeError, match="SERVICE_KEY"):
        core.validar_config(debug=False)
    monkeypatch.setenv("DAOP_CORE_SERVICE_KEY", CLAVE)
    monkeypatch.setenv("DAOP_CORE_URL", "http://core.interno:8000")
    with pytest.raises(RuntimeError, match="https"):
        core.validar_config(debug=False)
    core.validar_config(debug=True)  # en desarrollo se permite http
    monkeypatch.setenv("DAOP_CORE_HTTP_INTERNO", "1")
    core.validar_config(debug=False)
    monkeypatch.setenv("DAOP_CORE_URL", "http://localhost:8000")
    monkeypatch.delenv("DAOP_CORE_HTTP_INTERNO")
    core.validar_config(debug=False)


def test_sin_core_url_no_hay_integracion(monkeypatch):
    monkeypatch.delenv("DAOP_CORE_URL", raising=False)
    assert not core.integrado()
    core.validar_config(debug=False)


# ── Panel: login con Core ─────────────────────────────────────────────────────

def test_admin_entra_con_su_cuenta_de_core(client, core_falso, vinculado):
    core_falso.usuario("ana@clinica.com")
    r = entrar(client, "ana@clinica.com")
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin/")
    panel = client.get("/admin/")
    assert panel.status_code == 200
    assert "Clínica Sonrisa" in panel.get_data(as_text=True)


def test_credenciales_invalidas(client, core_falso, vinculado):
    core_falso.usuario("ana@clinica.com")
    r = entrar(client, "ana@clinica.com", "mala")
    assert r.status_code == 200
    assert "Credenciales inválidas" in r.get_data(as_text=True)
    assert client.get("/admin/").status_code == 302


def test_empresa_sin_vincular_o_rol_sin_acceso(client, core_falso, vinculado):
    core_falso.usuario("otro@x.com", tenant=str(uuid.uuid4()))
    r = entrar(client, "otro@x.com")
    assert "no tiene el agente configurado" in r.get_data(as_text=True)
    core_falso.usuario("emp@clinica.com", rol="EMPLEADO")
    r = entrar(client, "emp@clinica.com")
    assert "Tu rol no tiene acceso" in r.get_data(as_text=True)
    # La sesión que Core abrió para el intento queda revocada
    assert len(core_falso.revocados) == 2


def test_super_admin_de_core_entra_al_panel_super(client, core_falso):
    core_falso.usuario("root@daop.com", rol="SUPER_ADMIN", tenant=str(uuid.uuid4()))
    r = entrar(client, "root@daop.com")
    assert r.headers["Location"].endswith("/super/")
    assert client.get("/super/").status_code == 200


def test_usuario_local_no_entra_en_modo_integrado(client, core_falso, vinculado):
    from tests.conftest import PASSWORD, crear_usuario

    crear_usuario("local@x.com", "admin", vinculado.id)
    r = client.post("/login", data={"email": "local@x.com", "password": PASSWORD})
    assert "Credenciales inválidas" in r.get_data(as_text=True)


def test_core_caido_en_login(client, core_falso, vinculado):
    core_falso.caido = True
    r = entrar(client, "ana@clinica.com")
    assert "no está disponible" in r.get_data(as_text=True)


def test_autorizacion_pendiente_bloquea_el_panel(client, core_falso, vinculado):
    core_falso.usuario("nuevo@clinica.com", pendiente=True)
    r = entrar(client, "nuevo@clinica.com")
    assert "/autorizacion" in r.headers["Location"]
    assert "/autorizacion" in client.get("/admin/").headers["Location"]
    sin_marcar = client.post("/autorizacion", data={})
    assert "Debes aceptar" in sin_marcar.get_data(as_text=True)
    ok = client.post("/autorizacion?next=/admin/", data={"acepto": "y"})
    assert ok.headers["Location"].endswith("/admin/")
    assert "nuevo@clinica.com" not in core_falso.pendientes
    assert client.get("/admin/").status_code == 200


def test_revalidacion_detecta_usuario_desactivado(client, core_falso, vinculado, monkeypatch):
    from jarvis import auth

    core_falso.usuario("ana@clinica.com")
    entrar(client, "ana@clinica.com")
    monkeypatch.setattr(auth, "REVALIDAR_S", -1)  # revalidar en cada petición
    assert client.get("/admin/").status_code == 200
    core_falso.usuarios["ana@clinica.com"]["activo"] = False
    assert client.get("/admin/").status_code == 302  # sesión invalidada → login


def test_revalidacion_renueva_el_access_caducado(client, core_falso, vinculado, monkeypatch):
    from jarvis import auth

    core_falso.usuario("ana@clinica.com")
    entrar(client, "ana@clinica.com")
    core_falso.sesiones.clear()  # todos los access caducan
    monkeypatch.setattr(auth, "REVALIDAR_S", -1)
    assert client.get("/admin/").status_code == 200
    assert ("POST", "/auth/refresh") in core_falso.llamadas


def test_logout_revoca_en_core(client, core_falso, vinculado):
    core_falso.usuario("ana@clinica.com")
    entrar(client, "ana@clinica.com")
    client.get("/logout")
    assert len(core_falso.revocados) == 1
    assert client.get("/admin/").status_code == 302


def test_super_vincula_tenant_de_core_y_no_crea_admins_locales(client, core_falso, vinculado):
    core_falso.usuario("root@daop.com", rol="SUPER_ADMIN", tenant=str(uuid.uuid4()))
    entrar(client, "root@daop.com")
    datos = {"accion": "guardar", "nombre": "Otra", "color_primario": "#000000",
             "color_secundario": "#ffffff", "system_prompt": "x", "activo": "y"}
    client.post("/super/tenants/nuevo", data={**datos, "core_tenant_id": TENANT_CORE})
    assert db.session.execute(db.select(Tenant).where(Tenant.nombre == "Otra")).first() is None
    nuevo_id = str(uuid.uuid4())
    client.post("/super/tenants/nuevo", data={**datos, "core_tenant_id": nuevo_id.upper()})
    otra = db.session.execute(db.select(Tenant).where(Tenant.nombre == "Otra")).scalar_one()
    assert otra.core_tenant_id == nuevo_id
    r = client.post(f"/super/tenants/{otra.id}/admins",
                    data={"email": "a@b.com", "password": "x" * 12})
    assert r.status_code == 302
    from jarvis.db import User
    assert db.session.execute(db.select(User).where(User.email == "a@b.com")).first() is None


# ── Chat público: estado del tenant y cuota de IA ─────────────────────────────

def test_chat_consume_cuota_en_core(client, core_falso, vinculado, openai_falso):
    r = preguntar(client)
    assert r.status_code == 200
    assert core_falso.consumos == [{
        "prompt_tokens": 10, "completion_tokens": 5, "modelo": "gpt-5-mini", "costo": "0.000013",
    }]


def test_chat_sin_cuota_429_sin_llamar_al_modelo(client, core_falso, vinculado, openai_falso):
    core_falso.disponible = 100
    r = preguntar(client)
    assert r.status_code == 429
    assert r.get_json()["error"] == "cuota_agotada"
    assert openai_falso.peticiones == []


def test_chat_no_disponible_si_tenant_suspendido_o_sin_modulo(client, core_falso, vinculado):
    core_falso.tenants[TENANT_CORE]["modulo_habilitado"] = False
    assert client.get("/c/sonrisa").status_code == 404
    core.limpiar_cache()
    core_falso.tenants[TENANT_CORE] = {"activo": False, "modulo_habilitado": True}
    assert client.get("/c/sonrisa").status_code == 404


def test_chat_de_empresa_sin_vincular_404(client, core_falso, tenant):
    assert client.get("/c/sonrisa").status_code == 404


def test_chat_core_caido_503(client, core_falso, vinculado, openai_falso):
    core_falso.caido = True
    assert client.get("/c/sonrisa").status_code == 503
    assert openai_falso.peticiones == []


def test_estado_del_tenant_se_cachea(client, core_falso, vinculado, openai_falso):
    preguntar(client)
    preguntar(client)
    consultas = [c for c in core_falso.llamadas if c == ("GET", f"/servicios/tenants/{TENANT_CORE}")]
    assert len(consultas) == 1


def test_consumo_no_registrado_no_rompe_la_respuesta(client, core_falso, vinculado, openai_falso,
                                                     caplog):
    original = core_falso.__call__

    def falla_consume(metodo, ruta, **kw):
        if ruta.endswith("/quotas/consume"):
            raise core.CoreNoDisponible("Timeout")
        return original(metodo, ruta, **kw)

    core._http = falla_consume  # monkeypatch de core_falso lo restaura al terminar
    r = preguntar(client)
    assert r.status_code == 200
    assert "Consumo NO registrado" in caplog.text


def test_clave_de_servicio_no_llega_al_navegador(client, core_falso, vinculado):
    assert CLAVE not in client.get("/c/sonrisa").get_data(as_text=True)


def test_flask_app_sigue_igual(core_falso):
    assert flask_app.config["SESSION_COOKIE_HTTPONLY"] is True


def test_clave_de_servicio_mal_configurada_es_503(client, core_falso, vinculado, openai_falso,
                                                   monkeypatch):
    # Un error de configuración no debe parecerle al visitante "límite del plan" ni 404
    monkeypatch.setenv("DAOP_CORE_SERVICE_KEY", "clave-equivocada")
    assert client.get("/c/sonrisa").status_code == 503
    core.limpiar_cache()
    monkeypatch.setattr(core._ClienteAgente, "estado_tenant",
                        lambda *_a, **_k: {"activo": True, "modulo_habilitado": True})
    r = preguntar(client)
    assert r.status_code == 503
    assert openai_falso.peticiones == []
