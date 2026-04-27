"""Acciones seguras que DAOP puede ejecutar sobre el PC (Windows)."""
import os
import re
import urllib.parse
import webbrowser
import subprocess
from pathlib import Path

import requests

# Apps conocidas → comando que las arranca en Windows.
# Si no está en la lista, se intenta arrancar por nombre directo.
APPS_CONOCIDAS = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "firefox": "firefox",
    "notepad": "notepad",
    "bloc de notas": "notepad",
    "calculadora": "calc",
    "calc": "calc",
    "explorador": "explorer",
    "explorer": "explorer",
    "cmd": "cmd",
    "powershell": "powershell",
    "spotify": "spotify",
    "vscode": "code",
    "code": "code",
    "visual studio code": "code",
    "word": "winword",
    "excel": "excel",
    "outlook": "outlook",
}


def abrir_app(nombre: str) -> str:
    """Abre una aplicación instalada en Windows."""
    clave = (nombre or "").strip().lower()
    if not clave:
        return "Falta el nombre de la app."
    comando = APPS_CONOCIDAS.get(clave, clave)
    try:
        subprocess.Popen(comando, shell=True)
        return f"Abriendo {nombre}."
    except Exception as e:
        return f"No pude abrir {nombre}: {e}"


def abrir_url(url: str) -> str:
    """Abre una URL en el navegador por defecto."""
    url = (url or "").strip()
    if not url:
        return "Falta la URL."
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        webbrowser.open(url)
        return f"Abriendo {url}."
    except Exception as e:
        return f"No pude abrir la URL: {e}"


def abrir_archivo(ruta: str) -> str:
    """Abre un archivo o carpeta con la app por defecto del sistema."""
    ruta = (ruta or "").strip().strip('"')
    if not ruta:
        return "Falta la ruta."
    p = Path(os.path.expandvars(os.path.expanduser(ruta)))
    if not p.exists():
        return f"No existe la ruta: {p}"
    try:
        os.startfile(str(p))
        return f"Abriendo {p}."
    except Exception as e:
        return f"No pude abrir {p}: {e}"


def reproducir_youtube(consulta: str) -> str:
    """Busca en YouTube y abre el primer video directamente (con autoplay).
    Si la consulta es ya una URL o un video ID, lo abre directamente."""
    consulta = (consulta or "").strip()
    if not consulta:
        return "Falta qué buscar."

    if "youtube.com/watch" in consulta or "youtu.be/" in consulta:
        webbrowser.open(consulta)
        return f"Abriendo {consulta}."

    if re.fullmatch(r"[A-Za-z0-9_-]{11}", consulta):
        url = f"https://www.youtube.com/watch?v={consulta}&autoplay=1"
        webbrowser.open(url)
        return f"Reproduciendo video {consulta}."

    try:
        busqueda = urllib.parse.quote(consulta)
        r = requests.get(
            f"https://www.youtube.com/results?search_query={busqueda}",
            headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "es-ES,es;q=0.9"},
            timeout=10,
        )
        ids = re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', r.text)
        if ids:
            url = f"https://www.youtube.com/watch?v={ids[0]}&autoplay=1"
            webbrowser.open(url)
            return f"Reproduciendo: {consulta}."
    except Exception:
        pass

    busqueda = urllib.parse.quote(consulta)
    url = f"https://www.youtube.com/results?search_query={busqueda}"
    webbrowser.open(url)
    return f"No pude resolver el primer resultado, abrí la búsqueda de '{consulta}'."


def listar_carpeta(ruta: str = "") -> str:
    """Lista el contenido de una carpeta. Por defecto, el escritorio."""
    ruta = (ruta or "").strip().strip('"')
    if not ruta:
        ruta = str(Path.home() / "Desktop")
    p = Path(os.path.expandvars(os.path.expanduser(ruta)))
    if not p.exists():
        return f"No existe la ruta: {p}"
    if not p.is_dir():
        return f"No es una carpeta: {p}"
    try:
        items = sorted(os.listdir(p))
    except Exception as e:
        return f"No pude leer {p}: {e}"
    if not items:
        return f"{p} está vacía."
    return f"Contenido de {p}:\n" + "\n".join(items[:100])


HERRAMIENTAS = [
    {
        "name": "abrir_app",
        "description": "Abre una aplicación instalada en el PC (Chrome, Notepad, Calculadora, Spotify, VSCode, etc.).",
        "input_schema": {
            "type": "object",
            "properties": {
                "nombre": {"type": "string", "description": "Nombre de la app, p.ej. 'chrome', 'spotify'."}
            },
            "required": ["nombre"],
        },
    },
    {
        "name": "abrir_url",
        "description": "Abre una URL en el navegador por defecto.",
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "La URL completa o el dominio."}
            },
            "required": ["url"],
        },
    },
    {
        "name": "abrir_archivo",
        "description": "Abre un archivo o carpeta con la app por defecto. Acepta rutas con %USERPROFILE%, ~, etc.",
        "input_schema": {
            "type": "object",
            "properties": {
                "ruta": {"type": "string", "description": "Ruta absoluta del archivo o carpeta."}
            },
            "required": ["ruta"],
        },
    },
    {
        "name": "reproducir_youtube",
        "description": "Busca un video en YouTube y abre el primer resultado directamente (con autoplay). Acepta nombre de canción, título de video, URL de YouTube o video ID.",
        "input_schema": {
            "type": "object",
            "properties": {
                "consulta": {"type": "string", "description": "Lo que quieres reproducir, p.ej. 'lofi hip hop', 'bohemian rhapsody queen', o una URL."}
            },
            "required": ["consulta"],
        },
    },
    {
        "name": "listar_carpeta",
        "description": "Lista los archivos de una carpeta. Si no se da ruta, usa el escritorio.",
        "input_schema": {
            "type": "object",
            "properties": {
                "ruta": {"type": "string", "description": "Ruta de la carpeta. Opcional."}
            },
        },
    },
]


_DISPATCH = {
    "abrir_app": abrir_app,
    "abrir_url": abrir_url,
    "abrir_archivo": abrir_archivo,
    "reproducir_youtube": reproducir_youtube,
    "listar_carpeta": listar_carpeta,
}


def ejecutar(nombre: str, argumentos: dict) -> str:
    """Ejecuta una herramienta por nombre."""
    fn = _DISPATCH.get(nombre)
    if fn is None:
        return f"Herramienta desconocida: {nombre}"
    try:
        return fn(**(argumentos or {}))
    except TypeError as e:
        return f"Argumentos inválidos para {nombre}: {e}"
    except Exception as e:
        return f"Error ejecutando {nombre}: {e}"
