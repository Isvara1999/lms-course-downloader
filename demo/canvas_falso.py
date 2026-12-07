"""Canvas SIMULADO con datos inventados, para probar la app completa sin ninguna cuenta ni Internet.

Imita lo justo de la API de Canvas: usuario, cursos, módulos, páginas y archivos. Incluye a propósito
casos que fallan (un archivo "dado de baja" y un "PDF" que en realidad es una página de login) para que
se vea cómo la app los explica.
"""
from aiohttp import web

PUERTO = 18900
BASE = f"http://localhost:{PUERTO}"
SESION = "demo"

CURSOS = {
    101: "INTRODUCCIÓN A LA PROGRAMACIÓN (ejemplo)",
    102: "ESTADÍSTICA APLICADA (ejemplo)",
    103: "HISTORIA DEL DISEÑO (ejemplo)",
}

# id -> (nombre del archivo, comportamiento)
ARCHIVOS = {
    11: ("Guía de estudio.pdf", "ok"),
    12: ("Lectura 1 - Variables y tipos.pdf", "ok"),
    13: ("Lectura 2 - Funciones.pdf", "ok"),
    14: ("Anexo retirado por la cátedra.pdf", "baja"),         # responde 404
    15: ("Presentación (copia dañada).pdf", "login"),           # responde 200 con una página HTML
}


def pdf_minimo(titulo: str) -> bytes:
    """Un PDF válido de una página con el título, construido a mano (sin dependencias)."""
    texto = titulo.encode("latin-1", "replace").replace(b"(", b"[").replace(b")", b"]")
    contenido = b"BT /F1 20 Tf 72 720 Td (" + texto + b") Tj ET"
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(contenido)).encode() + b" >>\nstream\n" + contenido + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    cuerpo, posiciones = b"%PDF-1.4\n", []
    for i, obj in enumerate(objetos, 1):
        posiciones.append(len(cuerpo))
        cuerpo += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    inicio_xref = len(cuerpo)
    xref = b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    for p in posiciones:
        xref += b"%010d 00000 n \n" % p
    trailer = b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objetos) + 1, inicio_xref)
    return cuerpo + xref + trailer


def _pagina_material(cid):
    return f"""
      <h2>Material del módulo 1</h2>
      <p><a href="/courses/{cid}/files/11/download">Guía de estudio</a></p>
      <p><a href="https://www.youtube.com/watch?v=demo123">Video: introducción a la programación</a></p>
      <p><a href="https://articulos.ejemplo.test/que-es-un-algoritmo">Qué es un algoritmo (artículo)</a></p>
      <p><a href="https://articulos.ejemplo.test/recurso-eliminado">Recurso que ya no existe</a></p>
      <p><a href="https://articulos.ejemplo.test/contenido-protegido">Artículo con bloqueo anti-bots</a></p>
      <p><a href="https://drive.google.com/file/d/EJEMPLO/view">Carpeta compartida de ejercicios</a></p>
      <p><a href="https://www.python.org/">Sitio oficial del lenguaje</a></p>
    """


def crear_app():
    def protegido(f):
        async def w(req):
            if req.cookies.get("canvas_session") != SESION:
                return web.json_response({"errors": "unauthorized"}, status=401)
            return await f(req)
        return w

    def curso_id(req):
        cid = int(req.match_info["cid"])
        if cid not in CURSOS:
            raise web.HTTPNotFound()
        return cid

    @protegido
    async def usuario(req):
        return web.json_response({"id": 1, "name": "Estudiante de Ejemplo"})

    @protegido
    async def cursos(req):
        return web.json_response([{"id": i, "name": n} for i, n in CURSOS.items()])

    @protegido
    async def curso(req):
        cid = curso_id(req)
        return web.json_response({"id": cid, "name": CURSOS[cid]})

    @protegido
    async def modulos(req):
        curso_id(req)
        return web.json_response([
            {"id": 1, "name": "Módulo 1 · Fundamentos", "items_count": 3, "items": [
                {"type": "File", "title": "Guía de estudio", "content_id": 11},
                {"type": "Page", "title": "Material del módulo 1", "page_url": "material-modulo-1"},
                {"type": "File", "title": "Lectura 1", "content_id": 12}]},
            {"id": 2, "name": "Módulo 2 · Funciones", "items_count": 3, "items": [
                {"type": "File", "title": "Lectura 2", "content_id": 13},
                {"type": "File", "title": "Anexo", "content_id": 14},
                {"type": "File", "title": "Presentación", "content_id": 15}]},
        ])

    @protegido
    async def paginas(req):
        cid = curso_id(req)
        return web.json_response([
            {"url": "material-modulo-1", "title": "Material del módulo 1", "body": _pagina_material(cid)},
            {"url": "pagina-de-inicio", "title": "Página de inicio", "body": "<p>Bienvenida al curso de ejemplo.</p>"},
        ])

    @protegido
    async def pagina(req):
        return web.json_response({"errors": "not found"}, status=404)

    @protegido
    async def portada(req):
        return web.json_response({"errors": "no hay portada"}, status=404)

    @protegido
    async def archivos(req):
        cid = curso_id(req)
        return web.json_response([
            {"id": i, "display_name": nombre, "url": f"{BASE}/files/{cid}/{i}/download?verifier=demo"}
            for i, (nombre, _) in ARCHIVOS.items()])

    async def descarga(req):
        nombre, modo = ARCHIVOS[int(req.match_info["fid"])]
        if modo == "baja":
            return web.Response(status=404, text="El archivo fue retirado")
        if modo == "login":
            return web.Response(body=b"<html><body>Inicia sesion para continuar</body></html>", content_type="text/html")
        return web.Response(body=pdf_minimo(nombre.removesuffix(".pdf")), content_type="application/pdf")

    app = web.Application()
    app.add_routes([
        web.get("/api/v1/users/self", usuario), web.get("/api/v1/courses", cursos),
        web.get("/api/v1/courses/{cid}", curso), web.get("/api/v1/courses/{cid}/modules", modulos),
        web.get("/api/v1/courses/{cid}/pages", paginas), web.get("/api/v1/courses/{cid}/pages/{slug}", pagina),
        web.get("/api/v1/courses/{cid}/front_page", portada), web.get("/api/v1/courses/{cid}/files", archivos),
        web.get("/files/{cid}/{fid}/download", descarga),
    ])
    return app
