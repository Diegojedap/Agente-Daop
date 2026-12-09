"""Cliente HTTP de DAOP Core.

Modo integrado: se activa al definir ``DAOP_CORE_URL``. Entonces Core es la fuente de
verdad de cuentas, empresas (tenants), planes, módulos y cuota de IA:

- Panel: los administradores entran con su cuenta de Core (``/auth/login``); el Agente
  guarda sus tokens en la sesión y los revalida contra Core cada pocos segundos.
- Chat público (visitantes anónimos, sin usuario de Core): usa la API de servicios
  internos de Core (``/servicios/...``) con ``X-Service-Key``.

Sin ``DAOP_CORE_URL`` el Agente funciona solo (usuarios y empresas locales).

Nunca se registran tokens, contraseñas ni la clave de servicio en los logs.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)

TIMEOUT_S = float(os.getenv("DAOP_CORE_TIMEOUT", "5"))
# Segundos que se reutiliza el estado de un tenant (activo, módulo habilitado)
CACHE_TENANT_S = int(os.getenv("DAOP_CORE_CACHE_TENANT", "60"))

# Roles de Core que pueden entrar al panel del Agente
ROLES_ADMIN_CORE = frozenset({"PROPIETARIO", "SOCIO", "ADMIN_EMPRESA", "ADMIN_GENERAL"})


class ErrorCore(Exception):
    """Core respondió con un error. ``codigo`` es el ``detail`` de Core."""

    def __init__(self, status: int, codigo: str):
        super().__init__(f"{status} {codigo}")
        self.status = status
        self.codigo = codigo


class CoreNoDisponible(Exception):
    """Core no respondió (red, timeout o 5xx)."""


def url_base() -> str:
    return (os.getenv("DAOP_CORE_URL") or "").rstrip("/")


def integrado() -> bool:
    return bool(url_base())


def modulo() -> str:
    """Código del módulo del Agente en el catálogo de Core."""
    return os.getenv("DAOP_CORE_MODULO", "agente")


def validar_config(debug: bool) -> None:
    """Falla al arrancar si el modo integrado está mal configurado."""
    if not integrado():
        return
    if not os.getenv("DAOP_CORE_SERVICE_KEY"):
        raise RuntimeError("DAOP_CORE_URL requiere DAOP_CORE_SERVICE_KEY (clave de servicio de Core).")
    partes = urlparse(url_base())
    local = partes.hostname in {"localhost", "127.0.0.1", "::1"}
    if (
        partes.scheme != "https"
        and not debug
        and not local
        and os.getenv("DAOP_CORE_HTTP_INTERNO") != "1"
    ):
        raise RuntimeError(
            "DAOP_CORE_URL debe usar https en producción (contraseñas y claves viajan por "
            "esa conexión). En una red privada cifrada usa DAOP_CORE_HTTP_INTERNO=1."
        )


# ── Transporte ────────────────────────────────────────────────────────────────

_sesion = requests.Session()


def _http(metodo: str, ruta: str, *, headers=None, json=None, params=None):
    """Hace la petición y devuelve (status, cuerpo JSON o None). Punto único (tests)."""
    try:
        r = _sesion.request(
            metodo, url_base() + ruta, headers=headers, json=json, params=params,
            timeout=TIMEOUT_S,
        )
    except requests.RequestException as exc:
        raise CoreNoDisponible(type(exc).__name__) from None
    try:
        cuerpo = r.json() if r.content else None
    except ValueError:
        cuerpo = None
    return r.status_code, cuerpo


def _pedir(metodo: str, ruta: str, esperado: tuple[int, ...], **kw):
    status, cuerpo = _http(metodo, ruta, **kw)
    if status >= 500:
        raise CoreNoDisponible(str(status))
    if status not in esperado:
        detalle = cuerpo.get("detail") if isinstance(cuerpo, dict) else None
        if isinstance(detalle, dict):
            detalle = detalle.get("codigo")
        raise ErrorCore(status, detalle if isinstance(detalle, str) else "ERROR")
    return cuerpo


def _bearer(access: str) -> dict:
    return {"Authorization": f"Bearer {access}"}


def _servicio() -> dict:
    return {"X-Service-Key": os.getenv("DAOP_CORE_SERVICE_KEY", "")}


# ── Cuentas (panel) ───────────────────────────────────────────────────────────

def login(correo: str, password: str) -> dict:
    """``{access_token, refresh_token, autorizacion_pendiente}``. ErrorCore si falla."""
    return _pedir("POST", "/auth/login", (200,), json={"correo": correo, "password": password})


def yo(access: str) -> dict:
    return _pedir("GET", "/auth/me", (200,), headers=_bearer(access))


def estado_autorizacion(access: str) -> dict:
    return _pedir("GET", "/privacidad/autorizacion", (200,), headers=_bearer(access))


def autorizar(access: str) -> None:
    _pedir("POST", "/privacidad/autorizacion", (201,), headers=_bearer(access),
           json={"otorgada": True})


def refrescar(refresh: str) -> dict:
    """Refresh rotativo: devuelve ``access_token`` y un ``refresh_token`` nuevo."""
    return _pedir("POST", "/auth/refresh", (200,), json={"refresh_token": refresh})


def logout(refresh: str) -> None:
    """Revoca el refresh en Core. Best effort: un fallo no impide cerrar la sesión local."""
    try:
        _pedir("POST", "/auth/logout", (204,), json={"refresh_token": refresh})
    except (ErrorCore, CoreNoDisponible) as exc:
        logger.warning("No se pudo revocar la sesión en Core: %s", exc)


# ── Servicios (chat público) ──────────────────────────────────────────────────

_cache: dict[str, tuple[float, dict]] = {}
_cache_lock = threading.Lock()


def estado_tenant(core_tenant_id: str) -> dict:
    """``{activo, modulo_habilitado, ...}`` del tenant, con caché de CACHE_TENANT_S."""
    ahora = time.monotonic()
    with _cache_lock:
        guardado = _cache.get(core_tenant_id)
        if guardado and ahora - guardado[0] < CACHE_TENANT_S:
            return guardado[1]
    estado = _pedir(
        "GET", f"/servicios/tenants/{core_tenant_id}", (200,),
        headers=_servicio(), params={"modulo": modulo()},
    )
    with _cache_lock:
        _cache[core_tenant_id] = (ahora, estado)
    return estado


def limpiar_cache() -> None:
    with _cache_lock:
        _cache.clear()


def tenant_disponible(core_tenant_id: str | None) -> bool:
    """True si el tenant existe en Core, está activo y su plan incluye el módulo."""
    if not core_tenant_id:
        return False
    try:
        estado = estado_tenant(core_tenant_id)
    except ErrorCore as exc:
        if exc.status == 404:
            return False  # el tenant ya no existe en Core
        # Clave de servicio mal configurada u otro error: no es culpa del visitante
        logger.error("Core rechazó la consulta del tenant: %s", exc)
        raise CoreNoDisponible(exc.codigo) from None
    return bool(estado.get("activo")) and bool(estado.get("modulo_habilitado"))


def hay_cuota(core_tenant_id: str, tokens_estimados: int) -> bool:
    """Gate previo a llamar al modelo. False si no hay cuota o el tenant está bloqueado."""
    try:
        _pedir(
            "POST", f"/servicios/tenants/{core_tenant_id}/quotas/check", (200,),
            headers=_servicio(), json={"estimated_tokens": max(1, tokens_estimados)},
        )
        return True
    except ErrorCore as exc:
        if exc.status in (404, 429) or exc.codigo == "TENANT_INACTIVO":
            return False
        raise


def registrar_consumo(
    core_tenant_id: str, prompt_tokens: int, completion_tokens: int, modelo_ia: str,
    costo_usd: float,
) -> bool:
    """Reporta el consumo real a Core. No lanza: el gasto ya ocurrió y la respuesta al
    visitante no debe fallar por esto; un fallo queda en el log para conciliar."""
    costo = Decimal(str(costo_usd)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    try:
        _pedir(
            "POST", f"/servicios/tenants/{core_tenant_id}/quotas/consume", (201,),
            headers=_servicio(),
            json={
                "prompt_tokens": int(prompt_tokens),
                "completion_tokens": int(completion_tokens),
                "modelo": modelo_ia,
                "costo": str(costo),
            },
        )
        return True
    except (ErrorCore, CoreNoDisponible) as exc:
        logger.error(
            "Consumo NO registrado en Core (tenant %s, %s+%s tokens, modelo %s): %s",
            core_tenant_id, prompt_tokens, completion_tokens, modelo_ia, exc,
        )
        return False
