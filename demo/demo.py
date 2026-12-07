"""Demo de LMS Course Downloader: la app COMPLETA contra un Canvas simulado con datos inventados.

No necesita cuenta de Canvas, Internet, Chrome ni configuración, y no toca tus carpetas ni tu configuración real.

    python demo/demo.py                  # arranca y abre http://localhost:8765
    python demo/demo.py --sin-navegador  # arranca sin abrir el navegador

En la interfaz pulsa «Conectar», elige un curso y mira el progreso. El curso de ejemplo incluye, a propósito,
un archivo retirado por la cátedra, un «PDF» que en realidad es una página de login, enlaces a videos y a
artículos web (uno de ellos ya no existe pero se recupera de una copia archivada, y otro bloquea descargas).

Todo lo que saldría a Internet (guardar páginas con Chrome, abrir sitios externos, Wayback Machine) está
reemplazado por simulaciones; solo cambian esas tres funciones, el resto del código es el real.
"""
import argparse
import asyncio
import json
import os
import sys
import tempfile
import types
import webbrowser
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import canvas_falso  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="lms_demo_"))
DESCARGAS = TMP / "Descargas"

# Configuración aislada ANTES de importar la app: no lee tu config.local.json ni escribe en tus carpetas.
os.environ["LMS_DL_CONFIG"] = str(TMP / "sin_config.json")
os.environ["LMS_DL_ADAPTADORES"] = str(TMP / "sin_adaptadores")
os.environ["CANVAS_API_URL"] = canvas_falso.BASE
os.environ["CANVAS_DIR_BASE"] = str(DESCARGAS)
os.environ["LOCALAPPDATA"] = str(TMP)

import manifiesto  # noqa: E402

manifiesto.RUTA_DB = str(TMP / "manifiesto.db")

import main  # noqa: E402
import scraper as S  # noqa: E402
from aiohttp import web  # noqa: E402


def _simular_red():
    """Reemplaza lo que saldría a Internet por respuestas simuladas."""
    def inspeccionar(self, url):
        if "recurso-eliminado" in url:
            return 404, url, "text/html", ""
        if "contenido-protegido" in url:
            return 403, url, "text/html", ""
        return 200, url, "text/html", "<html><title>Qué es un algoritmo</title></html>"

    def imprimir(self, url, ruta):
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "wb") as f:
            f.write(canvas_falso.pdf_minimo(Path(ruta).stem))
        return True, None

    S.CanvasScraper._inspeccionar = inspeccionar
    S.CanvasScraper._imprimir_pdf = imprimir
    # Solo el "recurso eliminado" tiene una copia archivada en la simulación
    S.CanvasScraper._wayback_ts = lambda self, url: "20240115000000" if "recurso-eliminado" in url else None


def _ocultar_rutas():
    """Los mensajes muestran la carpeta de descargas: se reemplaza la ruta real por «Descargas»."""
    reales = {str(DESCARGAS), str(DESCARGAS).replace("\\", "/")}

    def ocultar(v):
        if isinstance(v, str):
            for r in reales:
                v = v.replace(r, "Descargas")
            return v
        if isinstance(v, dict):
            return {k: ocultar(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [ocultar(x) for x in v]
        return v

    main.json = types.SimpleNamespace(dumps=lambda o, **kw: json.dumps(ocultar(o), **kw))


async def principal(puerto, abrir_navegador):
    import uvicorn

    runner = web.AppRunner(canvas_falso.crear_app())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", canvas_falso.PUERTO).start()

    # Sesión ya "conectada" (en la app real la envía la extensión del navegador)
    main.sesion_canvas.update(cookies={"canvas_session": canvas_falso.SESION}, nombre="Estudiante de Ejemplo")

    url = f"http://localhost:{puerto}"
    servidor = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=puerto, log_level="warning"))
    print(f"\n  Demo lista en {url}\n  Pulsa «Conectar», elige un curso y mira el progreso.  (Ctrl+C para salir)\n")
    if abrir_navegador:
        asyncio.get_running_loop().call_later(1.0, lambda: webbrowser.open(url))
    try:
        await servidor.serve()
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Demo con un Canvas simulado")
    ap.add_argument("--puerto", type=int, default=8765)
    ap.add_argument("--sin-navegador", action="store_true")
    args = ap.parse_args()
    _simular_red()
    _ocultar_rutas()
    try:
        asyncio.run(principal(args.puerto, not args.sin_navegador))
    except KeyboardInterrupt:
        pass
