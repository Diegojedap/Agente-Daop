"""Helpers para subir y borrar logos de tenants."""
import os
from pathlib import Path

from flask import current_app
from werkzeug.utils import secure_filename

EXTENSIONES_OK = {"png", "jpg", "jpeg", "webp", "svg", "gif"}


def _carpeta_logos() -> Path:
    return Path(current_app.static_folder) / "uploads" / "logos"


def guardar_logo(file_storage, tenant_id: int) -> str | None:
    """Guarda el archivo subido como logo del tenant. Devuelve la ruta relativa a /static."""
    if not file_storage or not file_storage.filename:
        return None
    nombre = secure_filename(file_storage.filename)
    ext = nombre.rsplit(".", 1)[-1].lower() if "." in nombre else ""
    if ext not in EXTENSIONES_OK:
        raise ValueError(f"Extensión '{ext}' no permitida. Usa: {', '.join(sorted(EXTENSIONES_OK))}")

    carpeta = _carpeta_logos()
    carpeta.mkdir(parents=True, exist_ok=True)

    # Borrar logos previos del tenant (otra extensión)
    for viejo in carpeta.glob(f"{tenant_id}.*"):
        try:
            viejo.unlink()
        except OSError:
            pass

    destino = carpeta / f"{tenant_id}.{ext}"
    file_storage.save(str(destino))
    return f"uploads/logos/{tenant_id}.{ext}"


def borrar_logo(tenant_id: int):
    for viejo in _carpeta_logos().glob(f"{tenant_id}.*"):
        try:
            viejo.unlink()
        except OSError:
            pass
