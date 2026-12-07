"""Configuración común de los tests.

Todo se aísla en una carpeta temporal ANTES de importar la app: así los tests nunca leen tu
`config.local.json`, nunca escriben en tus carpetas reales ni en tu base de datos de descargas.
"""
import asyncio
import os
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "backend"))

TMP = Path(tempfile.mkdtemp(prefix="lms_course_downloader_tests_"))
PUERTO = 18799
os.environ["LMS_DL_CONFIG"] = str(TMP / "no_existe.json")   # ignora config.local.json
os.environ["CANVAS_API_URL"] = f"http://localhost:{PUERTO}"          # "localhost": aiohttp acepta cookies
os.environ["CANVAS_DIR_BASE"] = str(TMP / "descargas")
os.environ["LMS_DL_ADAPTADORES"] = str(TMP / "sin_adaptadores")   # no cargar adaptadores locales reales
os.environ["LOCALAPPDATA"] = str(TMP)                                # manifiesto SQLite en la carpeta temporal

import manifiesto  # noqa: E402

manifiesto.RUTA_DB = str(TMP / "manifiesto.db")


@asynccontextmanager
async def servidor(app, puerto=PUERTO):
    """Levanta una app aiohttp.web (Canvas simulado) en localhost durante el bloque."""
    from aiohttp import web
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", puerto).start()
    try:
        yield f"http://localhost:{puerto}"
    finally:
        await runner.cleanup()


def correr(coro):
    return asyncio.run(coro)
