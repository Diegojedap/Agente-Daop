"""Integración con DAOP Core a través del SDK oficial ``daop-core-client``.

Modo integrado: se activa al definir ``DAOP_CORE_URL``. Entonces Core es la fuente de
verdad de cuentas, empresas (tenants), planes, módulos y cuota de IA:

- Panel: los administradores entran con su cuenta de Core (``/auth/login``); el Agente
  guarda sus tokens en la sesión y los revalida contra Core cada pocos segundos.
- Chat público (visitantes anónimos, sin usuario de Core): usa la API de servicios
  internos de Core (``/servicios/...``) con ``X-Service-Key``.

Sin ``DAOP_CORE_URL`` el Agente funciona solo (usuarios y empresas locales).

Este módulo es una fachada fina sobre :class:`daop_core.CoreClient`: conserva las
funciones que usa el resto del Agente y lee la configuración del entorno en cada uso
(los tests la cambian en caliente). Nunca se registran tokens, contraseñas ni la clave
de servicio en los logs.
"""
from __future__ import annotations

import os
import threading

from daop_core import ROLES_ADMIN, CoreClient, CoreNoDisponible, ErrorCore, validar_url

__all__ = [
    "ROLES_ADMIN_CORE", "CoreNoDisponible", "ErrorCore", "autorizar", "estado_autorizacion",
    "estado_tenant", "hay_cuota", "integrado", "limpiar_cache", "login", "logout", "modulo",
    "refrescar", "registrar_consumo", "tenant_disponible", "url_base", "validar_config", "yo",
]

# Roles de Core que pueden entrar al panel del Agente
ROLES_ADMIN_CORE = ROLES_ADMIN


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
    try:
        validar_url(url_base(), permitir_http=debug or os.getenv("DAOP_CORE_HTTP_INTERNO") == "1")
    except ValueError:
        raise RuntimeError(
            "DAOP_CORE_URL debe usar https en producción (contraseñas y claves viajan por "
            "esa conexión). En una red privada cifrada usa DAOP_CORE_HTTP_INTERNO=1."
        ) from None


# ── Cliente del SDK ───────────────────────────────────────────────────────────

class _ClienteAgente(CoreClient):
    """Envía todas las peticiones por :func:`_http` del módulo (punto único para tests)."""

    def _http(self, metodo, ruta, **kw):
        return _http(metodo, ruta, **kw)


def _http(metodo: str, ruta: str, **kw):
    """Hace la petición con el transporte del SDK y devuelve (status, cuerpo JSON o None)."""
    return CoreClient._http(_cliente(), metodo, ruta, **kw)


_lock = threading.Lock()
_actual: tuple[tuple, CoreClient] | None = None


def _cliente() -> CoreClient:
    """Cliente para la configuración vigente; se recrea si cambia el entorno.

    ``validar_config`` ya exigió https al arrancar, por eso aquí se permite http."""
    global _actual
    config = (
        url_base(), os.getenv("DAOP_CORE_SERVICE_KEY", ""), modulo(),
        float(os.getenv("DAOP_CORE_TIMEOUT", "5")), float(os.getenv("DAOP_CORE_CACHE_TENANT", "60")),
    )
    with _lock:
        if _actual is None or _actual[0] != config:
            url, clave, mod, timeout, cache_s = config
            _actual = (config, _ClienteAgente(
                url, service_key=clave or None, modulo=mod, timeout=timeout,
                cache_tenant_s=cache_s, permitir_http=True,
            ))
        return _actual[1]


def limpiar_cache() -> None:
    with _lock:
        if _actual is not None:
            _actual[1].limpiar_cache()


# ── Cuentas (panel) ───────────────────────────────────────────────────────────

def login(correo: str, password: str) -> dict:
    """``{access_token, refresh_token, autorizacion_pendiente}``. ErrorCore si falla."""
    return _cliente().login(correo, password)


def yo(access: str) -> dict:
    return _cliente().yo(access)


def estado_autorizacion(access: str) -> dict:
    return _cliente().estado_autorizacion(access)


def autorizar(access: str) -> None:
    _cliente().autorizar(access)


def refrescar(refresh: str) -> dict:
    """Refresh rotativo: devuelve ``access_token`` y un ``refresh_token`` nuevo."""
    return _cliente().refrescar(refresh)


def logout(refresh: str) -> None:
    """Revoca el refresh en Core. Best effort: un fallo no impide cerrar la sesión local."""
    _cliente().logout(refresh)


# ── Servicios (chat público) ──────────────────────────────────────────────────

def estado_tenant(core_tenant_id: str) -> dict:
    """``{activo, modulo_habilitado, ...}`` del tenant, con caché de DAOP_CORE_CACHE_TENANT s."""
    return _cliente().estado_tenant(core_tenant_id)


def tenant_disponible(core_tenant_id: str | None) -> bool:
    """True si el tenant existe en Core, está activo y su plan incluye el módulo."""
    return _cliente().tenant_disponible(core_tenant_id)


def hay_cuota(core_tenant_id: str, tokens_estimados: int) -> bool:
    """Gate previo a llamar al modelo. False si no hay cuota o el tenant está bloqueado."""
    return _cliente().hay_cuota(core_tenant_id, tokens_estimados)


def registrar_consumo(
    core_tenant_id: str, prompt_tokens: int, completion_tokens: int, modelo_ia: str,
    costo_usd: float,
) -> bool:
    """Reporta el consumo real a Core. No lanza: un fallo queda en el log para conciliar."""
    return _cliente().registrar_consumo(
        core_tenant_id, prompt_tokens, completion_tokens, modelo_ia, costo_usd,
    )
