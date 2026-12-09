"""Herramientas que el modelo puede invocar desde el chat público.

REGLAS para añadir una herramienta (el chat es público y el texto del usuario
puede manipular al modelo):
  - Se ejecuta en el servidor y solo lee/escribe datos DEL TENANT de la conversación.
  - Nunca ejecuta comandos del sistema, ni abre/lista archivos o URLs arbitrarias.
  - Valida y acota sus argumentos; devuelve texto corto sin detalles internos.

Hoy no hay ninguna: el asistente responde con su prompt y su base de conocimiento.
"""
from __future__ import annotations

HERRAMIENTAS: list[dict] = []

_DISPATCH: dict = {}


def ejecutar(nombre: str, argumentos: dict) -> str:
    """Ejecuta una herramienta registrada; cualquier otro nombre se rechaza."""
    fn = _DISPATCH.get(nombre)
    if fn is None:
        return f"Herramienta no disponible: {nombre}"
    try:
        return fn(**(argumentos or {}))
    except TypeError:
        return f"Argumentos inválidos para {nombre}."
    except Exception:
        return f"No se pudo ejecutar {nombre}."
