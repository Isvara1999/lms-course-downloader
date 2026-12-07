"""Mecanismo de adaptadores opcionales.

El núcleo es genérico: funciona con cualquier Canvas. Algunos cursos usan sitios o visores propios de una
institución; esa lógica NO vive en el núcleo sino en *adaptadores*: módulos Python que se colocan en
`backend/adaptadores_locales/` (carpeta que no se versiona) y se activan desde `config.local.json`:

    "adaptadores": { "mi_adaptador": { "host": "visor.mi-institucion.edu" } }

Un adaptador es un archivo `.py` que define una clase `ADAPTADOR` (subclase de `Adaptador`). El núcleo la
instancia por cada scraper y le pregunta, para cada URL que encuentra, si la reconoce.
"""
import importlib.util
import os
import sys
from pathlib import Path

DIR_LOCAL = Path(os.environ.get("LMS_DL_ADAPTADORES") or Path(__file__).resolve().parent / "adaptadores_locales")


class Adaptador:
    """Interfaz que puede implementar un adaptador. Todos los métodos son opcionales."""

    @classmethod
    def activo(cls, cfg: dict) -> bool:
        """¿Debe usarse con esta configuración? Por defecto, solo si tiene alguna configuración."""
        return bool(cfg)

    def __init__(self, scraper, cfg: dict):
        self.sc = scraper      # el CanvasScraper en curso (para emitir eventos, registrar rutas, etc.)
        self.cfg = cfg

    @property
    def hosts_ignorados(self) -> tuple:
        """Dominios que el núcleo no debe tratar como enlaces web genéricos (los maneja el adaptador)."""
        return ()

    def reconoce(self, url: str) -> bool:
        return False

    def variantes(self, url: str) -> list:
        """URLs alternativas del mismo archivo (p. ej. distinto uso de mayúsculas). La original va primero."""
        return [url]

    def limpiar_nombre(self, nombre: str) -> str:
        return nombre

    def get(self, url: str, **kw):
        """Cómo pedir esta URL. Por defecto, la sesión HTTP normal del núcleo."""
        return self.sc.http.get(url, **kw)

    def reintentar(self, url: str, **kw):
        """Otra forma de pedir `url` cuando la sesión normal recibió 403/429/503 o falló el TLS.
        Debe devolver una respuesta tipo `requests`, o None si no aplica (por defecto)."""
        return None

    async def tareas_desde_url(self, url: str, ruta_base: str, ctx: dict) -> list:
        """Tareas de descarga `(url, ruta, sesion, referer)` que se deducen de una URL (iframe, enlace, ítem)."""
        return []

    async def tareas_desde_html(self, html: str, ruta_base: str, ctx: dict) -> list:
        """Tareas que se deducen escaneando el HTML crudo de una página de Canvas."""
        return []


def cargar_modulo(ruta):
    """Importa un archivo .py por su ruta (sin necesidad de que sea un paquete)."""
    ruta = Path(ruta)
    spec = importlib.util.spec_from_file_location(f"adaptador_{ruta.stem}", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def cargar_adaptadores(cfg_todos: dict, directorio=None):
    """Lista de `(nombre, clase, cfg)` de los adaptadores presentes Y activos. Un adaptador roto no
    detiene la app: se avisa por consola y se sigue sin él."""
    directorio = Path(directorio) if directorio else DIR_LOCAL
    if not directorio.is_dir():
        return []
    # los adaptadores pueden importar los módulos del backend (utilidades, adaptadores...)
    raiz = str(Path(__file__).resolve().parent)
    if raiz not in sys.path:
        sys.path.insert(0, raiz)
    encontrados = []
    for archivo in sorted(directorio.glob("*.py")):
        if archivo.name.startswith("_"):
            continue
        try:
            clase = getattr(cargar_modulo(archivo), "ADAPTADOR", None)
            cfg = (cfg_todos or {}).get(archivo.stem, {})
            if clase is not None and clase.activo(cfg):
                encontrados.append((archivo.stem, clase, cfg))
        except Exception as e:  # noqa: BLE001
            print(f"[adaptadores] no se pudo cargar {archivo.name}: {type(e).__name__}: {e}", file=sys.stderr)
    return encontrados
