"""Recorrido completo contra un Canvas simulado (sin red real):
descubrimiento paralelo, páginas paginadas, archivos buenos y rotos, enlaces, y repetición de corridas."""
import asyncio
import collections
import os
import sqlite3

import pytest
from aiohttp import web

import manifiesto
import scraper as S
from conftest import PUERTO, correr, servidor

PDF = b"%PDF-1.4\n" + b"contenido de prueba " * 200
BASE = f"http://localhost:{PUERTO}"

PAGINAS = {
    "modulos": {"url": "modulos", "title": "Módulos", "body": """
        <p><a href="/courses/777/files/5/download">Guía</a>
           <a href="/courses/777/files/6/download">Guía rota</a>
           <iframe src="https://www.youtube.com/embed/abc123"></iframe>
           <a href="https://articulo.example.test/lectura">Artículo</a>
           <a href="/courses/777/pages/tercera">tercera</a></p>"""},
    "otra-pagina": {"url": "otra-pagina", "title": "Otra página",
                    "body": '<p>nada <a href="https://www.youtube.com/watch?v=xyz">video</a></p>'},
}


def _canvas_falso(estado):
    def protegido(f):
        async def w(req):
            if req.cookies.get("canvas_session") != "ok":
                return web.json_response({"errors": "unauthorized"}, status=401)
            return await f(req)
        return w

    @protegido
    async def curso(req): return web.json_response({"id": 777, "name": "CURSO PRUEBA"})

    @protegido
    async def modulos(req):
        return web.json_response([{"id": 1, "name": "Módulo 1", "items_count": 2, "items": [
            {"type": "Page", "title": "Otra", "page_url": "otra-pagina"},
            {"type": "File", "title": "Guía", "content_id": 5}]}])

    @protegido
    async def paginas(req):
        if req.query.get("page") == "2":
            return web.json_response([PAGINAS["otra-pagina"]])
        return web.json_response([PAGINAS["modulos"]], headers={"Link": f'<{BASE}/api/v1/courses/777/pages?page=2>; rel="next"'})

    @protegido
    async def pagina(req):
        if req.match_info["slug"] == "tercera":  # solo alcanzable siguiendo enlaces (no está en el listado)
            return web.json_response({"url": "tercera", "title": "Tercera",
                                      "body": '<a href="/courses/777/files/5/download">otra vez la guía</a>'})
        return web.json_response({"errors": "not found"}, status=404)

    @protegido
    async def portada(req): return web.json_response({"errors": "no hay"}, status=404)

    @protegido
    async def archivos(req):
        return web.json_response([
            {"id": 5, "display_name": "Guia 1.pdf", "url": f"{BASE}/files/5/download?verifier=a"},
            {"id": 6, "display_name": "Guia rota.pdf", "url": f"{BASE}/files/6/download?verifier=b"}])

    async def dl5(req):
        if estado["dl5_baja"]:
            return web.Response(status=404, text="dado de baja")
        return web.Response(body=PDF, content_type="application/pdf")

    async def dl6(req):  # responde 200 pero con una página de login en vez del PDF
        return web.Response(body=b"<html><body>Inicia sesion</body></html>", content_type="text/html")

    app = web.Application()
    app.add_routes([
        web.get("/api/v1/courses/777", curso), web.get("/api/v1/courses/777/modules", modulos),
        web.get("/api/v1/courses/777/pages", paginas), web.get("/api/v1/courses/777/pages/{slug}", pagina),
        web.get("/api/v1/courses/777/front_page", portada), web.get("/api/v1/courses/777/files", archivos),
        web.get("/files/5/download", dl5), web.get("/files/6/download", dl6)])
    return app


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    """Todo lo que saldría a Internet (Chrome, sitios externos, Wayback) se reemplaza por stubs."""
    def imprimir(self, url, ruta):
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        open(ruta, "wb").write(b"%PDF-1.4 simulado " + b"x" * 3000)
        return True, None
    monkeypatch.setattr(S.CanvasScraper, "_imprimir_pdf", imprimir)
    monkeypatch.setattr(S.CanvasScraper, "_inspeccionar",
                        lambda self, url: (200, url, "text/html", "<html><title>Artículo de prueba</title></html>"))
    monkeypatch.setattr(S.CanvasScraper, "_wayback_ts", lambda self, url: None)


async def _correr(etiqueta=""):
    q = asyncio.Queue()
    s = S.CanvasScraper(cookies={"canvas_session": "ok"}, event_queue=q)
    tarea = asyncio.create_task(s.scrape_course(777))
    eventos = []
    while True:
        ev = await q.get()
        eventos.append(ev)
        if ev["type"] in ("done", "error"):
            break
    await tarea
    return eventos


def _buscar(raiz, nombre):
    """Rutas de un archivo en cualquier carpeta del curso. Si varias páginas lo enlazan, la carpeta final
    depende de cuál se procese primero (van en paralelo); el manifiesto evita que se duplique."""
    return [os.path.join(d, f) for d, _, fs in os.walk(raiz) for f in fs if f == nombre]


def _por_tipo(eventos, tipo):
    return [e for e in eventos if e["type"] == tipo]


def test_recorrido_completo_y_memoria_entre_corridas():
    estado = {"dl5_baja": False}
    raiz = os.path.join(S.DIRECTORIO_BASE, "CURSO PRUEBA")

    async def caso():
        async with servidor(_canvas_falso(estado)):
            # ---- corrida 1: primera vez
            ev1 = await _correr()
            # ---- corrida 2: nada nuevo -> todo se omite
            ev2 = await _correr()
            # ---- corrida 3: un PDF dañado en disco -> se aparta y se vuelve a bajar
            (pdf,) = _buscar(raiz, "Guia 1.pdf")
            open(pdf, "wb").write(b"<html>error de servidor</html>")
            ev3 = await _correr()
            # el estado del disco se captura AQUÍ, antes de que la corrida 4 borre el archivo a propósito
            reparados = [c for c in _buscar(raiz, "Guia 1.pdf") if S._archivo_valido(c)]
            apartado = any(f.endswith(".corrupto") for _, _, fs in os.walk(raiz) for f in fs)
            # ---- corrida 4: el archivo "se da de baja" en el servidor -> el error recuerda que antes funcionaba
            estado["dl5_baja"] = True
            for copia in _buscar(raiz, "Guia 1.pdf"):
                os.remove(copia)
            ev4 = await _correr()
        return ev1, ev2, ev3, ev4, raiz, reparados, apartado

    ev1, ev2, ev3, ev4, raiz, reparados, apartado = correr(caso())

    # corrida 1
    assert len(_por_tipo(ev1, "file_ok")) == 1                       # la guía (enlazada 3 veces) se baja UNA vez
    errores = _por_tipo(ev1, "file_error")
    assert len(errores) == 1 and errores[0]["data"]["error_type"] == "invalido"  # el "PDF" que era una página de login
    assert any("Tercera" in e["message"] for e in _por_tipo(ev1, "scan"))        # páginas halladas por enlaces, fuera del listado
    estados = collections.Counter(e["data"]["estado"] for e in _por_tipo(ev1, "link"))
    assert estados == {"video": 2, "pdf_guardado": 1}                # 2 videos como enlace; el artículo, como PDF
    assert os.path.exists(os.path.join(raiz, "Enlaces de lecturas.md"))
    assert not [f for d, _, fs in os.walk(raiz) for f in fs if f.endswith(".part")]

    # corrida 2
    assert len(_por_tipo(ev2, "file_ok")) == 0 and len(_por_tipo(ev2, "file_skip")) == 1

    # corrida 3
    assert apartado                                                                 # el dañado se apartó como .corrupto
    assert len(reparados) == 1 and len(_por_tipo(ev3, "file_ok")) == 1              # y se volvió a bajar, sin duplicar

    # corrida 4
    err4 = [e for e in _por_tipo(ev4, "file_error") if e["data"]["name"] == "Guia 1.pdf"]
    assert err4 and err4[0]["data"].get("antes_ok"), "debe avisar que este archivo antes se descargaba bien"

    # memoria SQLite: el archivo bueno quedó 'error' pero conserva cuándo funcionó por última vez
    db = sqlite3.connect(manifiesto.RUTA_DB)
    filas = db.execute("SELECT estado, ultimo_ok IS NOT NULL FROM descargas WHERE url LIKE '%/files/5/%'").fetchall()
    assert filas == [("error", 1)]


def test_sin_sesion_canvas_responde_error_claro():
    async def caso():
        async with servidor(_canvas_falso({"dl5_baja": False})):
            q = asyncio.Queue()
            s = S.CanvasScraper(cookies={"canvas_session": "invalida"}, event_queue=q)
            await s.scrape_course(777)
            return await q.get(), await q.get()
    eventos = correr(caso())
    assert any(e["type"] == "error" and "401" in e["message"] for e in eventos)
