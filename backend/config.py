"""Configuración de la app. Nada específico de una persona o institución vive en el código.

Orden de prioridad (de mayor a menor):
  1. Variables de entorno:  CANVAS_API_URL, CANVAS_DIR_BASE
  2. Archivo `backend/config.local.json` (NO se versiona; ver `config.example.json`)
  3. Valores por defecto

Claves del JSON:
  canvas_url          URL base de tu Canvas, p. ej. "https://tu-institucion.instructure.com"
  directorio_base     Carpeta donde se guardan las descargas
  titulos_ignorados   Páginas cuyo título contenga alguna de estas palabras se saltan
  adaptadores         (opcional) Configuración de adaptadores locales para sitios propios de una institución:
                      {"nombre_del_archivo": {...}}; ver adaptadores.py
"""
import json
import os
from pathlib import Path

_AQUI = Path(__file__).resolve().parent
TITULOS_IGNORADOS_POR_DEFECTO = ["conoce", "recorrido", "comunidad", "foro", "cierre"]


def _leer_json():
    ruta = Path(os.environ.get("LMS_DL_CONFIG") or (_AQUI / "config.local.json"))
    if not ruta.exists():
        return {}
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RuntimeError(f"No se pudo leer la configuración {ruta}: {e}") from e


_datos = _leer_json()

CANVAS_URL = (os.environ.get("CANVAS_API_URL") or _datos.get("canvas_url") or "").rstrip("/")
DIRECTORIO_BASE = (
    os.environ.get("CANVAS_DIR_BASE")
    or _datos.get("directorio_base")
    or str(Path.home() / "Canvas Descargas")
)
TITULOS_IGNORADOS = [t.lower() for t in _datos.get("titulos_ignorados", TITULOS_IGNORADOS_POR_DEFECTO)]
ADAPTADORES_CFG = _datos.get("adaptadores", {})
