"""Helpers para subir y borrar logos de tenants."""
from pathlib import Path

from flask import current_app
from werkzeug.utils import secure_filename

# SVG queda fuera a propósito: es texto XML (riesgo de scripts embebidos) y no
# aporta sobre PNG/JPG/WEBP/GIF para un logo. _detectar_tipo() SÍ reconoce svg,
# así que un SVG disfrazado de .png se rechaza por mismatch content-vs-extensión.
EXTENSIONES_OK = {"png", "jpg", "jpeg", "webp", "gif"}
MAX_LOGO_BYTES = 2 * 1024 * 1024  # 2 MB


def _carpeta_logos() -> Path:
    return Path(current_app.static_folder) / "uploads" / "logos"


def _familia_ext(ext: str) -> str:
    """Normaliza la extensión a una familia comparable con el tipo detectado."""
    return "jpg" if ext in ("jpg", "jpeg") else ext


def _detectar_tipo(data: bytes) -> str | None:
    """Detecta el tipo REAL del archivo por sus magic bytes (no confía en la extensión).

    Devuelve 'png' | 'jpg' | 'gif' | 'webp' | 'svg' o None si no es una imagen conocida.
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    # SVG es texto XML; permitir BOM/espacios iniciales.
    cabeza = data[:512].lstrip().lstrip(b"\xef\xbb\xbf").lstrip().lower()
    if cabeza.startswith(b"<?xml") or cabeza.startswith(b"<svg") or b"<svg" in cabeza:
        return "svg"
    return None


def guardar_logo(file_storage, tenant_id: int) -> str | None:
    """Guarda el archivo subido como logo del tenant. Devuelve la ruta relativa a /static.

    Valida: extensión permitida, tamaño máximo y que el CONTENIDO real coincida con
    una imagen soportada (defensa contra archivos renombrados a .png, etc.).
    """
    if not file_storage or not file_storage.filename:
        return None
    nombre = secure_filename(file_storage.filename)
    ext = nombre.rsplit(".", 1)[-1].lower() if "." in nombre else ""
    if ext not in EXTENSIONES_OK:
        raise ValueError(f"Extensión '{ext}' no permitida. Usa: {', '.join(sorted(EXTENSIONES_OK))}")

    data = file_storage.read()
    if not data:
        raise ValueError("El archivo está vacío.")
    if len(data) > MAX_LOGO_BYTES:
        raise ValueError(f"El logo supera el tamaño máximo de {MAX_LOGO_BYTES // (1024 * 1024)} MB.")

    tipo = _detectar_tipo(data)
    if tipo is None:
        raise ValueError("El archivo no parece una imagen válida.")
    if tipo != _familia_ext(ext):
        raise ValueError(
            f"El contenido del archivo ({tipo}) no coincide con la extensión '.{ext}'."
        )

    carpeta = _carpeta_logos()
    carpeta.mkdir(parents=True, exist_ok=True)

    # Borrar logos previos del tenant (otra extensión)
    for viejo in carpeta.glob(f"{tenant_id}.*"):
        try:
            viejo.unlink()
        except OSError:
            pass

    destino = carpeta / f"{tenant_id}.{ext}"
    with open(destino, "wb") as f:
        f.write(data)
    return f"uploads/logos/{tenant_id}.{ext}"


def borrar_logo(tenant_id: int):
    for viejo in _carpeta_logos().glob(f"{tenant_id}.*"):
        try:
            viejo.unlink()
        except OSError:
            pass
