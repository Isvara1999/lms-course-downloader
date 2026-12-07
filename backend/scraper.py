import os
import re
import asyncio
import contextvars
import hashlib
import html as html_lib
import shutil
import subprocess
import tempfile
import time
import urllib.parse

import aiohttp
import requests
import ssl
from requests.adapters import HTTPAdapter
from bs4 import BeautifulSoup

from canvas_api import CanvasAPI, CanvasError
from adaptadores import cargar_adaptadores
from config import ADAPTADORES_CFG, CANVAS_URL as API_URL, DIRECTORIO_BASE, TITULOS_IGNORADOS
from manifiesto import Manifiesto
from utilidades import EXT_AUDIO, EXT_DOCS, EXT_VIDEO, es_pagina_bloqueo, limpiar_nombre_archivo

# Adaptadores opcionales (lógica específica de una institución): carpeta local no versionada
ADAPTADORES_DISPONIBLES = cargar_adaptadores(ADAPTADORES_CFG)

HEADERS_NAVEGADOR = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Accept": "application/pdf,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

HOSTS_IGNORADOS = ("instructure.com", "webcache.googleusercontent.com", "facebook.com", "twitter.com", "x.com",
                   "instagram.com", "linkedin.com", "wa.me", "whatsapp.com", "tiktok.com")
HOSTS_VIDEO = ("youtube.com", "youtu.be", "vimeo.com", "loom.com", "wistia.com", "dailymotion.com",
               "twitch.tv", "zoom.us", "teams.microsoft.com", "meet.google.com")
HOSTS_DRIVE = ("drive.google.com", "docs.google.com")
EXT_TEXTO = (".html", ".htm", ".txt", ".csv", ".md", ".json", ".xml")
EXT_IMAGEN = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".bmp")
HOSTS_IMAGEN = ("gstatic.com", "articulate.com")  # miniaturas de Google: nunca son una lectura

_ruta_actual = contextvars.ContextVar("ruta_actual")


# ----------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------
def limpiar_nombre_carpeta(nombre):
    limpio = "".join(x for x in nombre if x.isalnum() or x in " -_()").strip()
    return limpio[:80]


def _nombre_de_cd(cd: str) -> str:
    """Extrae el nombre de archivo del header Content-Disposition."""
    if not cd:
        return ''
    # RFC 5987: filename*=UTF-8''nombre%20real.pdf
    m = re.search(r"filename\*=(?:UTF-8|utf-8)''([^\s;\"']+)", cd, re.IGNORECASE)
    if m:
        return limpiar_nombre_archivo(urllib.parse.unquote(m.group(1).strip()))
    # Clásico: filename="nombre.pdf" o filename=nombre.pdf
    m = re.search(r'filename=["\']?([^"\';\r\n]+)["\']?', cd, re.IGNORECASE)
    if m:
        return limpiar_nombre_archivo(urllib.parse.unquote(m.group(1).strip()))
    return ''


def _host_es(host, dominio):
    return host == dominio or host.endswith("." + dominio)


def _clave_url(url):
    """Identidad estable de una URL: sin esquema, sin query (salvo Google) y sin mayúsculas.
    Así http/https, el verifier de Canvas y M1L1.pdf/m1l1.pdf cuentan como el mismo recurso."""
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or "").lower()
    clave = f"{host}{urllib.parse.unquote(p.path)}".rstrip("/").lower()
    if "google.com" in host and p.query:
        clave += "?" + p.query
    return clave


def _buscar_navegador():
    """Chrome o Edge instalados (ambos Chromium: sirven para imprimir páginas a PDF)."""
    for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            for sub in (("Google", "Chrome", "Application", "chrome.exe"),
                        ("Microsoft", "Edge", "Application", "msedge.exe")):
                ruta = os.path.join(base, *sub)
                if os.path.exists(ruta):
                    return ruta
    return shutil.which("chrome") or shutil.which("msedge")


# ----------------------------------------------------------------------
# Escritura segura y validación de contenido
# ----------------------------------------------------------------------
def _validar_contenido(ruta, cabecera, total):
    """Devuelve None si el contenido parece correcto, o el motivo del rechazo."""
    if total == 0:
        return "El servidor devolvió un archivo vacío"
    ext = os.path.splitext(ruta)[1].lower()
    if ext == ".pdf" and b"%PDF" not in cabecera[:1024]:
        return "El servidor devolvió algo que no es un PDF (probablemente una página de error o de bloqueo)"
    if ext not in EXT_TEXTO and cabecera.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):
        return "El servidor devolvió una página HTML en lugar del archivo"
    return None


def _escribir_atomico(ruta, chunks, esperado=None):
    """Escribe a `ruta.part`, valida y recién entonces renombra. Si se corta la conexión o el
    contenido es inválido, NO queda un archivo a medias que luego se confunda con uno bueno.
    Devuelve (ok, motivo, sha256, bytes)."""
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    tmp = ruta + ".part"
    h = hashlib.sha256()
    cabecera, total = b"", 0
    try:
        with open(tmp, "wb") as f:
            for c in chunks:
                if len(cabecera) < 2048:
                    cabecera += c[:2048 - len(cabecera)]
                h.update(c)
                f.write(c)
                total += len(c)
        motivo = _validar_contenido(ruta, cabecera, total)
        if not motivo and esperado and total != esperado:
            motivo = f"Descarga incompleta ({total} de {esperado} bytes)"
        if motivo:
            os.remove(tmp)
            return False, motivo, None, total
        os.replace(tmp, ruta)
        return True, None, h.hexdigest(), total
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _tamano_esperado(headers):
    """Content-Length solo es comparable si el cuerpo no viene comprimido."""
    cl = headers.get("Content-Length")
    if cl and cl.isdigit() and not headers.get("Content-Encoding"):
        return int(cl)
    return None


def _archivo_valido(ruta):
    """Un archivo ya guardado es utilizable si no está vacío y (si es PDF) empieza como PDF.
    Los archivos "solo en la nube" de OneDrive no se leen (leerlos los descargaría): se asumen válidos."""
    try:
        st = os.stat(ruta)
    except OSError:
        return False
    if st.st_size == 0:
        return False
    if getattr(st, "st_file_attributes", 0) & (0x400000 | 0x40000):  # RECALL_ON_DATA_ACCESS / RECALL_ON_OPEN
        return True
    if ruta.lower().endswith(".pdf"):
        try:
            with open(ruta, "rb") as f:
                return b"%PDF" in f.read(1024)
        except OSError:
            return False
    return True


def _contexto_ssl():
    """Contexto TLS que SÍ verifica cadena y nombre del certificado, pero sin VERIFY_X509_STRICT:
    Python 3.13+ lo activa por defecto y hace fallar el handshake con muchos sitios válidos."""
    ctx = ssl.create_default_context()
    ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return ctx


_SSL_CTX = _contexto_ssl()


class _AdaptadorTLS(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        kwargs["ssl_context"] = _contexto_ssl()
        return super().init_poolmanager(*args, **kwargs)


class _ManifiestoNulo:
    """Si SQLite no está disponible, la app sigue funcionando sin memoria entre corridas."""
    def obtener(self, *a, **k): return None
    def registrar_ok(self, *a, **k): pass
    def registrar_error(self, *a, **k): pass


_manifiesto_global = None


def _manifiesto():
    global _manifiesto_global
    if _manifiesto_global is None:
        try:
            _manifiesto_global = Manifiesto()
        except Exception:
            _manifiesto_global = _ManifiestoNulo()
    return _manifiesto_global


# ----------------------------------------------------------------------
# Scraper
# ----------------------------------------------------------------------
class CanvasScraper:
    def __init__(self, api_key: str = None, event_queue: asyncio.Queue = None, cookies: dict = None):
        """Autentica con token (api_key) o con las cookies de sesión de Canvas (cookies)."""
        if not API_URL:
            raise ValueError("Falta configurar la URL de Canvas: copia backend/config.example.json a "
                             "backend/config.local.json y completa 'canvas_url' (o define CANVAS_API_URL)")
        if not api_key and not cookies:
            raise ValueError("Falta token o sesión de Canvas")
        self.api_key = api_key
        self.cookies = cookies or {}
        self.event_queue = event_queue
        self.api = None
        self.course_id = 0
        self.archivos = {}          # id de archivo de Canvas -> dict (de /courses/:id/files)
        self.pdfs_vistos = set()
        self.rutas_en_cola = set()
        self.origenes = {}          # ruta destino -> dict con de dónde se sacó el archivo
        self.intentos = {}          # ruta destino -> lista de URLs/variantes probadas
        self.meta = {}              # ruta planeada -> {"ruta", "tamano", "sha"} del archivo realmente guardado
        self.enlaces = []           # enlaces web/video hallados (no son descargas directas)
        self.enlaces_vistos = set()
        self.manifiesto = _manifiesto()
        self._sem_wayback = asyncio.Semaphore(2)
        self.http = requests.Session()
        self.http.headers.update({
            "User-Agent": HEADERS_NAVEGADOR["User-Agent"],
            "Accept": "text/html,application/pdf,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "es-AR,es;q=0.9,en;q=0.8",
        })
        self.http.mount("https://", _AdaptadorTLS())
        # adaptadores locales opcionales y los hosts que el núcleo debe dejarles a ellos
        self.adaptadores = [cls(self, cfg) for _, cls, cfg in ADAPTADORES_DISPONIBLES]
        self.hosts_ignorados = HOSTS_IGNORADOS + tuple(h for a in self.adaptadores for h in a.hosts_ignorados)

    def _adaptador_de(self, url):
        return next((a for a in self.adaptadores if a.reconoce(url)), None)

    def _variantes(self, url):
        """URLs alternativas del mismo archivo (las define el adaptador que reconozca la URL)."""
        a = self._adaptador_de(url)
        return a.variantes(url) if a else [url]

    def _limpiar_nombre_url(self, nombre, url):
        a = self._adaptador_de(url)
        return a.limpiar_nombre(nombre) if a else nombre

    def _get(self, url, **kw):
        """GET a un sitio externo con la sesión HTTP normal (TLS verificado). El núcleo no incluye ninguna
        forma de eludir protecciones anti-bots: si un sitio bloquea, queda marcado para abrirlo a mano.
        Un adaptador puede indicar cómo pedir sus propias URLs (`get`) u ofrecer un reintento (`reintentar`)."""
        a = self._adaptador_de(url)
        if a:
            return a.get(url, **kw)
        respuesta, error = None, None
        try:
            respuesta = self.http.get(url, **kw)
            if respuesta.status_code not in (403, 429, 503):
                return respuesta
        except requests.exceptions.SSLError as e:
            error = e
        for ad in self.adaptadores:
            alterna = ad.reintentar(url, **kw)
            if alterna is not None:
                if respuesta is not None:
                    respuesta.close()
                return alterna
        if respuesta is not None:
            return respuesta
        raise error

    # --- eventos -------------------------------------------------------
    async def emit(self, type: str, message: str, data: dict = None):
        data = dict(data or {})
        if type == "file_error":
            ruta = _ruta_actual.get(None)
            if ruta:
                data.setdefault("ruta", ruta)
                data.setdefault("origen", self.origenes.get(ruta, {}))
                data.setdefault("intentos", self.intentos.get(ruta, []))
            url = data.get("url")
            if url:
                clave = _clave_url(url)
                previo = self.manifiesto.obtener(self.course_id, clave)
                if previo and previo.get("ultimo_ok"):
                    data["antes_ok"] = time.strftime("%Y-%m-%d", time.localtime(previo["ultimo_ok"]))
                self.manifiesto.registrar_error(
                    self.course_id, clave, data.get("error_type"), message,
                    (data.get("origen") or {}).get("como", ""),
                )
        await self.event_queue.put({"type": type, "message": message, "data": data})

    def _anotar(self, tareas, desde, ctx, como, url_origen=None):
        """Registra de dónde salió cada tarea (sin pisar un origen más específico ya guardado)."""
        for t in tareas[desde:]:
            self.origenes.setdefault(t[1], {**ctx, "como": como, "url_origen": url_origen})

    def _ya_visto(self, url):
        clave = _clave_url(url)
        if clave in self.pdfs_vistos:
            return True
        self.pdfs_vistos.add(clave)
        return False

    def ruta_sin_conflicto(self, ruta):
        if ruta not in self.rutas_en_cola:
            self.rutas_en_cola.add(ruta)
            return ruta
        base, ext = os.path.splitext(ruta)
        for n in range(2, 200):
            nueva = f"{base}_{n}{ext}"
            if nueva not in self.rutas_en_cola:
                self.rutas_en_cola.add(nueva)
                return nueva
        return ruta

    # --- API de Canvas -------------------------------------------------
    def _nuevo_api(self):
        return CanvasAPI(API_URL, api_key=self.api_key, cookies=self.cookies)

    async def get_courses(self):
        async with self._nuevo_api() as api:
            cursos = await api.get_paginado(
                "/api/v1/courses", [("enrollment_state", "active"), ("per_page", 100)]
            )
        return [{"id": c["id"], "name": c["name"]} for c in cursos if c.get("name")]

    async def _get_archivo(self, file_id):
        """Datos de un archivo de Canvas: del listado ya cargado, o con una consulta puntual."""
        file_id = str(file_id)
        if file_id not in self.archivos:
            self.archivos[file_id] = await self.api.get_json(
                f"/api/v1/courses/{self.course_id}/files/{file_id}"
            )
        return self.archivos[file_id]

    # --- red externa ----------------------------------------------------
    def _get_texto(self, url, referer=None):
        headers = {"Referer": referer} if referer else {}
        # verify=False rompe Python 3.12+ (conflicto check_hostname vs CERT_NONE en urllib3 <2.0)
        resp = self._get(url, headers=headers, timeout=20)
        return resp.status_code, resp.url, resp.text

    def _descargar_externo(self, url, ruta_destino, referer=None):
        """Descarga de un sitio externo. Si un adaptador conoce variantes del nombre, las prueba en orden.
        Escritura atómica + validación: un 200 con HTML o un PDF cortado cuenta como fallo."""
        headers = {"Referer": referer} if referer else {}
        ruta_original = ruta_destino
        candidatas = self._variantes(url)
        intentos, ultimo_msg, ultimo_tipo = [], "Sin respuesta", "http"
        for cand in candidatas:
            etiqueta = cand.rsplit('/', 1)[-1] if len(candidatas) > 1 else cand
            resp = self._get(cand, headers=headers, stream=True, timeout=30)
            try:
                if resp.status_code != 200:
                    intentos.append(f"{etiqueta} → HTTP {resp.status_code}")
                    ultimo_msg, ultimo_tipo = f"HTTP {resp.status_code}", "http"
                    continue
                destino = ruta_destino
                if cand != url:
                    destino = os.path.join(os.path.dirname(ruta_destino), cand.rsplit('/', 1)[-1])
                nombre_cd = _nombre_de_cd(resp.headers.get('Content-Disposition', ''))
                if nombre_cd:
                    destino = os.path.join(os.path.dirname(destino), nombre_cd)
                ok, motivo, sha, total = _escribir_atomico(
                    destino, resp.iter_content(65536), _tamano_esperado(resp.headers)
                )
                if ok:
                    intentos.append(f"{etiqueta} → HTTP 200 ({total} bytes)")
                    self.intentos[ruta_original] = intentos
                    self.meta[ruta_original] = {"ruta": destino, "tamano": total, "sha": sha}
                    return "ok", None, None
                intentos.append(f"{etiqueta} → HTTP 200 pero inválido: {motivo}")
                ultimo_msg, ultimo_tipo = motivo, "invalido"
            finally:
                resp.close()
        self.intentos[ruta_original] = intentos
        return "error", ultimo_msg, ultimo_tipo

    # --- orquestación --------------------------------------------------
    async def scrape_course(self, course_id: int):
        await self.emit("info", "Iniciando scraper...", {"course_id": course_id})
        self.course_id = course_id
        async with self._nuevo_api() as api:
            self.api = api
            try:
                await self._scrape(course_id)
            finally:
                self.api = None

    async def _revisar_existentes(self, ruta_materia):
        """Limpia restos de corridas interrumpidas: `.part` huérfanos y archivos vacíos."""
        def revisar():
            parciales = vacios = 0
            for raiz, _, nombres in os.walk(ruta_materia):
                for nombre in nombres:
                    p = os.path.join(raiz, nombre)
                    try:
                        if nombre.endswith(".part"):
                            os.remove(p)
                            parciales += 1
                        elif os.path.getsize(p) == 0 and nombre.lower().endswith(tuple(EXT_DOCS)):
                            os.replace(p, p + ".corrupto")
                            vacios += 1
                    except OSError:
                        pass
            return parciales, vacios
        parciales, vacios = await asyncio.to_thread(revisar)
        if parciales or vacios:
            await self.emit("scan", f"Limpieza previa: {parciales} descargas incompletas y {vacios} archivos vacíos apartados")

    async def _scrape(self, course_id):
        try:
            curso = await self.api.get_json(f"/api/v1/courses/{course_id}")
        except CanvasError as e:
            await self.emit("error", f"Error al acceder al curso: {e}")
            return

        ruta_materia = os.path.join(DIRECTORIO_BASE, limpiar_nombre_carpeta(curso.get("name") or f"curso_{course_id}"))
        os.makedirs(ruta_materia, exist_ok=True)
        await self.emit("info", f"Carpeta base: {ruta_materia}")
        await self._revisar_existentes(ruta_materia)

        # 1. Descubrimiento: 4 consultas en paralelo (antes eran cientos, una por una)
        await self.emit("scan", "Leyendo módulos, páginas y archivos del curso...")
        base = f"/api/v1/courses/{course_id}"
        modulos, paginas, front, archivos = await asyncio.gather(
            self.api.get_paginado(f"{base}/modules", [("include[]", "items"), ("include[]", "content_details"), ("per_page", 100)]),
            self.api.get_paginado(f"{base}/pages", [("include[]", "body"), ("per_page", 100)]),
            self.api.get_json(f"{base}/front_page"),
            self.api.get_paginado(f"{base}/files", [("per_page", 100)]),
            return_exceptions=True,
        )
        for nombre, r in (("módulos", modulos), ("páginas", paginas), ("archivos", archivos)):
            if isinstance(r, Exception):
                await self.emit("scan", f"No se pudo leer {nombre}: {r}")
        modulos = modulos if isinstance(modulos, list) else []
        paginas = paginas if isinstance(paginas, list) else []
        if isinstance(archivos, list):
            self.archivos = {str(f["id"]): f for f in archivos if f.get("id") is not None}
        cache_paginas = {p["url"]: p for p in paginas if p.get("url")}
        if isinstance(front, dict) and front.get("url"):
            cache_paginas.setdefault(front["url"], front)

        visitadas, iniciales = set(), []

        def encolar(slug, destino):
            if slug and slug not in visitadas:
                visitadas.add(slug)
                destino.append(slug)

        if isinstance(front, dict):
            encolar(front.get("url"), iniciales)
        encolar("modulos", iniciales)
        for p in paginas:
            encolar(p.get("url"), iniciales)

        archivos_modulo = []   # (content_id, nombre_carpeta)
        urls_externas = []     # (url, nombre_carpeta, titulo_item)
        for modulo in modulos:
            nombre_modulo = limpiar_nombre_carpeta(modulo.get("name", ""))
            items = modulo.get("items")
            if not items and modulo.get("items_count", 0) > 0:
                try:
                    items = await self.api.get_paginado(f"{base}/modules/{modulo['id']}/items", [("per_page", 100)])
                except CanvasError as e:
                    await self.emit("scan", f"Error leyendo ítems de «{nombre_modulo}»: {e}")
            for item in items or []:
                tipo = item.get("type", "?")
                titulo = item.get("title", "sin título")
                await self.emit("scan", f"[{nombre_modulo}] {tipo}: {titulo}")
                if tipo == "Page":
                    encolar(item.get("page_url"), iniciales)
                elif tipo == "File" and item.get("content_id"):
                    archivos_modulo.append((item["content_id"], nombre_modulo))
                elif tipo in ("ExternalUrl", "ExternalTool") and item.get("external_url"):
                    urls_externas.append((item["external_url"], nombre_modulo, titulo))

        todas_las_tareas = []

        # 2. Recorrer páginas por niveles, cada nivel en paralelo
        sem_paginas = asyncio.Semaphore(8)
        actual = iniciales
        while actual:
            resultados = await asyncio.gather(*[
                self._procesar_pagina(slug, base, ruta_materia, cache_paginas, sem_paginas) for slug in actual
            ])
            siguiente = []
            for tareas, nuevos in resultados:
                todas_las_tareas.extend(tareas)
                for s in nuevos:
                    encolar(s, siguiente)
            actual = siguiente

        # 2b. Ítems externos de módulos y 2c. archivos directos de módulos, en paralelo
        sem_ext = asyncio.Semaphore(4)
        resultados = await asyncio.gather(
            *[self._procesar_externo(u, m, t, ruta_materia, sem_ext) for u, m, t in urls_externas],
            *[self._procesar_archivo_modulo(cid, m, ruta_materia, base) for cid, m in archivos_modulo],
        )
        for tareas in resultados:
            todas_las_tareas.extend(tareas)

        # 3. Descargar
        total = len(todas_las_tareas)
        await self.emit("download_start", f"{total} archivos en cola", {"total": total})

        sem = asyncio.Semaphore(15)

        async def descargar_con_sem(url, ruta, ses, ref):
            async with sem:
                await self.descargar_archivo(url, ruta, ses, ref)

        tasks = [asyncio.create_task(descargar_con_sem(*t)) for t in todas_las_tareas]
        if tasks:
            await asyncio.gather(*tasks)

        await self.procesar_enlaces_web(ruta_materia)
        await self.emit("done", "Descarga completada")

    async def _procesar_pagina(self, slug, base, ruta_materia, cache, sem):
        """Devuelve (tareas, slugs_nuevos) de una página de Canvas."""
        async with sem:
            pagina = cache.get(slug)
            if pagina is None or "body" not in pagina:
                try:
                    pagina = await self.api.get_json(f"{base}/pages/{urllib.parse.quote(slug, safe='')}")
                except CanvasError:
                    return [], []
            titulo = pagina.get("title") or slug
            if any(p in titulo.lower() for p in TITULOS_IGNORADOS):
                await self.emit("skip", f"Saltando: {titulo}")
                return [], []
            await self.emit("scan", f"Revisando: {titulo}")
            body = pagina.get("body")
            tareas = await self.extraer_tareas_de_html(
                body, ruta_materia, titulo, pagina_url=f"{API_URL}/courses/{self.course_id}/pages/{slug}",
            )
            nuevos = []
            if body:
                soup = BeautifulSoup(body, 'html.parser')
                for link in soup.find_all('a', href=True):
                    if '/pages/' in link['href']:
                        nuevos.append(link['href'].split('/pages/')[1].split('?')[0].split('#')[0])
            return tareas, nuevos

    async def _procesar_archivo_modulo(self, content_id, nombre_modulo, ruta_materia, base):
        try:
            archivo = await self._get_archivo(content_id)
            if not archivo.get("url") or self._ya_visto(archivo["url"]):
                return []
            nombre = archivo.get("display_name") or archivo.get("filename") or f"archivo_{content_id}"
            await self.emit("scan", f"Archivo de módulo: {nombre}")
            carpeta = os.path.join(ruta_materia, nombre_modulo)
            os.makedirs(carpeta, exist_ok=True)
            ruta = self.ruta_sin_conflicto(os.path.join(carpeta, limpiar_nombre_archivo(nombre)))
            self.origenes[ruta] = {"pagina": f"Módulo «{nombre_modulo}»", "pagina_url": f"{API_URL}/courses/{self.course_id}/modules",
                                   "como": f"Archivo adjunto directo del módulo ({nombre})", "url_origen": archivo["url"]}
            return [(archivo["url"], ruta, self.api.session, None)]
        except Exception:
            return []

    async def _procesar_externo(self, url_ext, nombre_modulo, titulo, ruta_materia, sem):
        """Ítem ExternalUrl/ExternalTool de un módulo."""
        tareas = []
        ctx_e = {"pagina": f"Módulo «{nombre_modulo}» > ítem «{titulo}»", "pagina_url": url_ext}
        async with sem:
            try:
                await self.emit("scan", f"Explorando externo: {titulo}")
                status, url_final, texto = await asyncio.to_thread(self._get_texto, url_ext)
                url_final = str(url_final)
                if status != 200 or es_pagina_bloqueo(texto, status):
                    await self.emit("scan", f"Sin acceso a: {titulo}")
                    return tareas
                texto = texto.replace('\\/', '/')

                carpeta = os.path.join(ruta_materia, nombre_modulo)
                os.makedirs(carpeta, exist_ok=True)

                pdfs_rel = re.findall(r'(assets/[^"\'<>\s]*?\.pdf)', texto, re.IGNORECASE)
                pdfs_abs = re.findall(r'(https?://[^"\'<>\s]*?\.pdf)', texto, re.IGNORECASE)
                for link in set(pdfs_rel + pdfs_abs):
                    url_pdf = link if link.startswith('http') else urllib.parse.urljoin(url_final, link)
                    if self._ya_visto(url_pdf):
                        continue
                    nombre_crudo = urllib.parse.unquote(url_pdf.split('/')[-1].split('?')[0])
                    ruta = self.ruta_sin_conflicto(os.path.join(carpeta, self._limpiar_nombre_url(nombre_crudo, url_pdf)))
                    tareas.append((url_pdf, ruta, None, url_final))

                # Si la URL final la reconoce un adaptador (visor propio de la institución), él deduce las descargas
                for a in self.adaptadores:
                    if a.reconoce(url_final):
                        tareas.extend(await a.tareas_desde_url(url_final, ruta_materia, ctx_e))
            except Exception as e:
                await self.emit("scan", f"Error en externo '{titulo}': {e}")
            finally:
                self._anotar(tareas, 0, ctx_e, "Encontrado en el contenido del ítem externo del módulo", url_ext)
        return tareas

    # ------------------------------------------------------------------
    # Descargas
    # ------------------------------------------------------------------
    def _ubicar_existente(self, url, ruta_destino, previo):
        """Devuelve la ruta de un archivo ya descargado y válido (por nombre, por variante de nombre
        que conozca un adaptador, o por lo que recuerda el manifiesto). Los dañados se apartan como `.corrupto`."""
        candidatos = [ruta_destino]
        if previo and previo.get("estado") == "ok" and previo.get("ruta"):
            candidatos.append(previo["ruta"])
        carpeta = os.path.dirname(ruta_destino)
        candidatos += [os.path.join(carpeta, v.rsplit('/', 1)[-1]) for v in self._variantes(url)]
        for c in candidatos:
            if os.path.exists(c):
                if _archivo_valido(c):
                    return c
                try:
                    os.replace(c, c + ".corrupto")
                except OSError:
                    pass
        return None

    async def _exito(self, clave, ruta_planeada, ruta_real, tamano, sha, texto="Guardado"):
        origen = (self.origenes.get(ruta_planeada) or {}).get("como", "")
        self.manifiesto.registrar_ok(self.course_id, clave, ruta_real, tamano, sha, origen)
        await self.emit("file_ok", texto, {"name": os.path.basename(ruta_real), "path": ruta_real, "size": tamano})
        return "ok"

    async def descargar_archivo(self, url, ruta_destino, sesion, referer=None):
        nombre = os.path.basename(ruta_destino)
        _ruta_actual.set(ruta_destino)
        clave = _clave_url(url)
        previo = self.manifiesto.obtener(self.course_id, clave)

        existente = self._ubicar_existente(url, ruta_destino, previo)
        if existente:
            await self.emit("file_skip", "Archivo ya existía", {"name": os.path.basename(existente), "path": existente})
            return "omitido"

        os.makedirs(os.path.dirname(ruta_destino), exist_ok=True)
        es_externo = 'instructure.com' not in url

        # Google Drive: requests no maneja bien drive.usercontent.google.com — usar aiohttp directamente
        if sesion is None and ('drive.google.com' in url or 'drive.usercontent.google.com' in url):
            try:
                conn = aiohttp.TCPConnector(ssl=_SSL_CTX)
                async with aiohttp.ClientSession(
                    connector=conn, headers={"User-Agent": HEADERS_NAVEGADOR["User-Agent"]}
                ) as gdrive_ses:
                    async with gdrive_ses.get(url, timeout=aiohttp.ClientTimeout(total=60)) as resp:
                        if resp.status == 200:
                            destino = ruta_destino
                            nombre_real = _nombre_de_cd(resp.headers.get('Content-Disposition', ''))
                            if nombre_real:
                                destino = os.path.join(os.path.dirname(ruta_destino), nombre_real)
                            contenido = await resp.read()
                            ok, motivo, sha, total = _escribir_atomico(destino, [contenido])
                            if ok:
                                return await self._exito(clave, ruta_destino, destino, total, sha)
                            await self.emit("file_error", motivo, {"name": nombre, "url": url, "error_type": "invalido"})
                            return "error"
                        await self.emit("file_error", f"HTTP {resp.status}", {"name": nombre, "url": url, "error_type": str(resp.status)})
            except Exception as e:
                await self.emit("file_error", str(e), {"name": nombre, "url": url, "error_type": "gdrive"})
            return "error"

        # Sin sesión aiohttp (sitios externos) → sesión HTTP normal
        if sesion is None:
            try:
                resultado, err_msg, err_type = await asyncio.to_thread(self._descargar_externo, url, ruta_destino, referer)
                if resultado == "ok":
                    m = self.meta.pop(ruta_destino)
                    return await self._exito(clave, ruta_destino, m["ruta"], m["tamano"], m["sha"])
                if await self._rescatar_wayback(url, ruta_destino, clave):
                    return "ok"
                await self.emit("file_error", err_msg or "Error de red", {"name": nombre, "url": url, "error_type": err_type or "red"})
            except Exception as e:
                if await self._rescatar_wayback(url, ruta_destino, clave):
                    return "ok"
                await self.emit("file_error", str(e), {"name": nombre, "url": url, "error_type": "red"})
            return "error"

        variantes = [
            {"headers": {"Referer": referer} if referer else {}, "ssl": _SSL_CTX},
            {"headers": {}, "ssl": _SSL_CTX},
        ]

        MAX_REINTENTOS = 2
        ultimo_error_msg = ""
        error_type = ""

        for intento in range(MAX_REINTENTOS + 1):
            for config in variantes:
                try:
                    async with sesion.get(url, headers=config["headers"], ssl=config["ssl"],
                                          timeout=aiohttp.ClientTimeout(total=60)) as resp:
                        if resp.status == 200:
                            content = await resp.read()
                            # Detectar pagina CF disfrazada de 200
                            if es_externo and es_pagina_bloqueo(content.decode('utf-8', errors='ignore'), 200):
                                ultimo_error_msg = "El sitio devolvió una página de bloqueo anti-bots"
                                error_type = "bloqueo"
                                break
                            ok, motivo, sha, total = _escribir_atomico(ruta_destino, [content], _tamano_esperado(resp.headers))
                            if ok:
                                return await self._exito(clave, ruta_destino, ruta_destino, total, sha)
                            ultimo_error_msg, error_type = motivo, "invalido"
                            break
                        elif resp.status in (403, 401):
                            ultimo_error_msg = f"Acceso Denegado (HTTP {resp.status})"
                            error_type = "auth"
                            continue
                        elif resp.status == 404:
                            await self.emit("file_error", "Link roto (404)", {"name": nombre, "url": url, "error_type": "404"})
                            return "error"
                        elif resp.status >= 500 or resp.status == 429:
                            ultimo_error_msg = f"Error de Servidor (HTTP {resp.status})"
                            error_type = "server"
                            break
                        else:
                            ultimo_error_msg = f"HTTP {resp.status}"
                            error_type = "http"
                            break
                except aiohttp.ClientSSLError:
                    ultimo_error_msg = "Error SSL: Certificado inválido"
                    error_type = "ssl"
                    continue
                except asyncio.TimeoutError:
                    ultimo_error_msg = "Timeout agotado"
                    error_type = "timeout"
                    break
                except Exception as e:
                    ultimo_error_msg = str(e)
                    error_type = type(e).__name__
                    break

            if intento < MAX_REINTENTOS:
                await asyncio.sleep(2 ** intento)

        # Último intento por la ruta de sitios externos (otra pila HTTP; un adaptador puede reintentar bloqueos)
        if es_externo:
            try:
                resultado, err_msg, err_type = await asyncio.to_thread(self._descargar_externo, url, ruta_destino, referer)
                if resultado == "ok":
                    m = self.meta.pop(ruta_destino)
                    return await self._exito(clave, ruta_destino, m["ruta"], m["tamano"], m["sha"])
                ultimo_error_msg = err_msg or ultimo_error_msg
                error_type = err_type or error_type
            except Exception as e:
                ultimo_error_msg = str(e)
                error_type = "red"

        if es_externo and await self._rescatar_wayback(url, ruta_destino, clave):
            return "ok"
        await self.emit("file_error", ultimo_error_msg, {"name": nombre, "url": url, "error_type": error_type})
        return "error"

    # ------------------------------------------------------------------
    # Wayback Machine: rescate de archivos y páginas que ya no están en su sitio original
    # ------------------------------------------------------------------
    def _wb_get(self, url, **kw):
        """GET a archive.org con reintentos: limita fuerte las peticiones (HTTP 429/503) y hay que esperar."""
        for intento in range(5):
            r = self.http.get(url, **kw)
            if r.status_code not in (429, 503) or intento == 4:
                return r
            ra = r.headers.get("Retry-After", "")
            espera = float(ra) if ra.replace(".", "", 1).isdigit() else 8 * 2 ** intento
            r.close()
            time.sleep(min(espera, 60))

    def _wayback_ts(self, url):
        """Fecha (AAAAMMDDhhmmss) de la copia archivada más cercana, o None si no hay."""
        try:
            r = self._wb_get("https://archive.org/wayback/available", params={"url": url}, timeout=30)
            if r.status_code != 200:
                return None
            snap = (r.json().get("archived_snapshots") or {}).get("closest") or {}
            if snap.get("available") and str(snap.get("status", "")).startswith("2"):
                return snap.get("timestamp")
        except Exception:
            pass
        return None

    @staticmethod
    def _fecha_wayback(ts):
        return f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"

    def _descargar_wayback(self, url, ruta_destino):
        """Baja los bytes originales (variante `id_`, sin la barra ni los cambios de Wayback)."""
        ts = self._wayback_ts(url)
        if not ts:
            return False, None, None, None, "Sin copia en Wayback Machine"
        r = self._wb_get(f"https://web.archive.org/web/{ts}id_/{url}", stream=True, timeout=60)
        try:
            if r.status_code != 200:
                return False, ts, None, None, f"Wayback respondió HTTP {r.status_code}"
            ok, motivo, sha, total = _escribir_atomico(ruta_destino, r.iter_content(65536), _tamano_esperado(r.headers))
            return ok, ts, total, sha, motivo
        finally:
            r.close()

    async def _rescatar_wayback(self, url, ruta_destino, clave):
        """Último recurso para un archivo que falló. Devuelve True si quedó guardado desde una copia."""
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        if any(_host_es(host, h) for h in ("instructure.com", "google.com", "googleusercontent.com")) or self._adaptador_de(url):
            return False
        async with self._sem_wayback:
            try:
                ok, ts, total, sha, motivo = await asyncio.to_thread(self._descargar_wayback, url, ruta_destino)
            except Exception as ex:
                self.intentos.setdefault(ruta_destino, []).append(f"Wayback → {type(ex).__name__}")
                return False
        if not ok:
            self.intentos.setdefault(ruta_destino, []).append(f"Wayback → {motivo}")
            return False
        fecha = self._fecha_wayback(ts)
        self.intentos.setdefault(ruta_destino, []).append(f"Wayback → copia del {fecha} (HTTP 200)")
        await self._exito(clave, ruta_destino, ruta_destino, total, sha, f"Guardado (copia archivada en Wayback Machine del {fecha})")
        return True

    # ------------------------------------------------------------------
    # Extracción desde el HTML de una página de Canvas
    # ------------------------------------------------------------------
    async def extraer_tareas_de_html(self, html_body, ruta_base, nombre_pagina, pagina_url=None):
        if not html_body:
            return []
        soup = BeautifulSoup(html_body, 'html.parser')
        tareas = []
        ctx = {"pagina": nombre_pagina, "pagina_url": pagina_url}
        carpeta_pagina = os.path.join(ruta_base, limpiar_nombre_carpeta(nombre_pagina))
        n0 = 0

        # Links de Google Drive (export=download)
        for tag in soup.find_all('a', href=True):
            href = tag['href'].replace('&amp;', '&')
            if 'drive.google.com/uc' not in href or 'export=download' not in href:
                continue
            if self._ya_visto(href):
                continue
            texto_link = limpiar_nombre_archivo(tag.get_text(strip=True)) or 'descarga_gdrive'
            os.makedirs(carpeta_pagina, exist_ok=True)
            ruta = self.ruta_sin_conflicto(os.path.join(carpeta_pagina, texto_link + '.pdf'))
            await self.emit("scan", f"Google Drive: {texto_link}")
            tareas.append((href, ruta, None, href))
        self._anotar(tareas, n0, ctx, "Enlace de Google Drive dentro de la página")
        n0 = len(tareas)

        # Archivos de Canvas enlazados (/files/ID)
        for tag in soup.find_all('a', href=True):
            href = tag['href']
            if '/files/' not in href:
                continue
            if 'instructure.com' not in href and not href.startswith('/'):
                continue
            try:
                file_id = href.split('/files/')[1].split('/')[0].split('?')[0]
                archivo = await self._get_archivo(file_id)
                if not archivo.get("url") or self._ya_visto(archivo["url"]):
                    continue
                os.makedirs(carpeta_pagina, exist_ok=True)
                nombre = archivo.get("display_name") or archivo.get("filename") or f"archivo_{file_id}"
                ruta = self.ruta_sin_conflicto(os.path.join(carpeta_pagina, limpiar_nombre_archivo(nombre)))
                tareas.append((archivo["url"], ruta, self.api.session, None))
            except Exception:
                pass
        self._anotar(tareas, n0, ctx, "Archivo de Canvas enlazado en la página (/files/)")

        # iframes (visores u otros sitios con PDFs)
        for iframe in soup.find_all('iframe', src=True):
            src = iframe['src']
            if not src.startswith('http'):
                continue
            host_if = (urllib.parse.urlparse(src).hostname or '').lower()
            if any(_host_es(host_if, h) for h in HOSTS_VIDEO):
                continue  # los videos se registran como enlace (ver _registrar_enlaces)
            adaptador = self._adaptador_de(src)
            if adaptador:  # un visor propio de la institución: lo resuelve su adaptador
                try:
                    tareas.extend(await adaptador.tareas_desde_url(src, ruta_base, ctx))
                except Exception:
                    pass
                continue
            n_i = len(tareas)
            try:
                subcarpeta = limpiar_nombre_carpeta(nombre_pagina)

                ruta_iframe = os.path.join(ruta_base, subcarpeta)

                if 'instructure.com' in src:
                    async with self.api.session.get(src, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                        if resp.status != 200:
                            continue
                        url_base_resp = str(resp.url)
                        texto = await resp.text()
                else:
                    status, url_base_resp, texto = await asyncio.to_thread(self._get_texto, src)
                    url_base_resp = str(url_base_resp)
                    if status != 200 or es_pagina_bloqueo(texto, status):
                        continue

                texto = texto.replace('\\/', '/')

                pdfs_rel = re.findall(r'(assets/[^"\'<>\s]*?\.pdf)', texto, re.IGNORECASE)
                pdfs_abs = re.findall(r'((?:https?:)?//[^"\'<>\s]*?\.pdf)', texto, re.IGNORECASE)
                for link in set(pdfs_rel + pdfs_abs):
                    if link.startswith('//'):
                        link = 'https:' + link
                    url_completa = link if link.startswith('http') else urllib.parse.urljoin(url_base_resp, link)
                    if self._ya_visto(url_completa):
                        continue
                    nombre_crudo = urllib.parse.unquote(url_completa.split('/')[-1].split('?')[0])
                    ruta = self.ruta_sin_conflicto(os.path.join(ruta_iframe, self._limpiar_nombre_url(nombre_crudo, url_completa)))
                    tareas.append((url_completa, ruta, None, url_base_resp))

                self._anotar(tareas, n_i, ctx, f"Encontrado dentro del iframe de la página ({subcarpeta})", src)
            except Exception:
                pass

        # Enlaces <a href> a un sitio que reconoce un adaptador (PDF directo o visor propio)
        n0 = len(tareas)
        for tag in soup.find_all('a', href=True):
            href = tag['href']
            adaptador = self._adaptador_de(href)
            if not adaptador:
                continue
            if re.search(r'\.pdf(\?|$)', href, re.IGNORECASE):
                if self._ya_visto(href):
                    continue
                nombre = adaptador.limpiar_nombre(urllib.parse.unquote(href.split('/')[-1].split('?')[0]))
                os.makedirs(carpeta_pagina, exist_ok=True)
                ruta = self.ruta_sin_conflicto(os.path.join(carpeta_pagina, limpiar_nombre_archivo(nombre)))
                tareas.append((href, ruta, None, href))
            else:
                try:
                    tareas.extend(await adaptador.tareas_desde_url(href, ruta_base, ctx))
                except Exception:
                    pass
        self._anotar(tareas, n0, ctx, "Enlace a un sitio manejado por un adaptador")

        # Escaneo amplio del HTML crudo (data-attrs, JS vars, JSON embebido) por cada adaptador
        for adaptador in self.adaptadores:
            try:
                tareas.extend(await adaptador.tareas_desde_html(html_body, ruta_base, ctx))
            except Exception:
                pass

        self._registrar_enlaces(soup, ruta_base, nombre_pagina, ctx, tareas)
        return tareas

    # ------------------------------------------------------------------
    # Enlaces web / videos (lecturas que NO son un PDF descargable)
    # ------------------------------------------------------------------
    def _registrar_enlaces(self, soup, ruta_base, nombre_pagina, ctx, tareas, carpeta_pag=None):
        """Junta los enlaces externos de la página (anchors, iframes/videos incrustados y URLs en el
        texto). Los que apuntan a un documento (pdf, docx...) se encolan como descarga; el resto
        (artículos, videos, Drive) se revisa después y se guarda como PDF o como enlace."""
        carpeta_pag = carpeta_pag or os.path.join(ruta_base, limpiar_nombre_carpeta(nombre_pagina))

        def procesar(href, titulo):
            if href.startswith('//'):
                href = 'https:' + href
            if not href.lower().startswith(('http://', 'https://')):
                return
            p = urllib.parse.urlparse(href)
            host = (p.hostname or '').lower()
            if not host or any(_host_es(host, h) for h in self.hosts_ignorados):
                return
            if 'drive.google.com/uc' in href and 'export=download' in href:
                return  # ya lo maneja el bloque de Google Drive
            norm = href.split('#')[0].rstrip('/')
            if norm in self.enlaces_vistos:
                return
            self.enlaces_vistos.add(norm)

            titulo = re.sub(r"\s*\(?Enlaces? a un sitio externo\.?\)?\.?", "", titulo or "", flags=re.IGNORECASE).strip() or href
            ext = os.path.splitext(urllib.parse.unquote(p.path).lower())[1]

            if ext in EXT_IMAGEN or any(_host_es(host, h) for h in HOSTS_IMAGEN):
                return  # imágenes ilustrativas: no son lecturas

            if ext in EXT_DOCS:
                if self._ya_visto(href):
                    return
                nombre = limpiar_nombre_archivo(os.path.basename(urllib.parse.unquote(p.path)) or titulo)
                ruta = self.ruta_sin_conflicto(os.path.join(carpeta_pag, "Archivos enlazados", nombre))
                tareas.append((href, ruta, None, ctx.get("pagina_url")))
                self.origenes[ruta] = {**ctx, "como": f"Enlace directo a un archivo ({ext}) con el texto «{titulo}»", "url_origen": href}
                return

            if ext in EXT_VIDEO or any(_host_es(host, h) for h in HOSTS_VIDEO):
                tipo = "video"
            elif any(_host_es(host, h) for h in HOSTS_DRIVE):
                tipo = "drive"
            elif p.path in ("", "/") and not p.query:
                tipo = "sitio"  # portada de un sitio: no es una lectura concreta
            else:
                tipo = "web"
            self.enlaces.append({
                "titulo": titulo, "url": href, "tipo": tipo,
                "pagina": ctx.get("pagina"), "pagina_url": ctx.get("pagina_url"),
                "carpeta": os.path.join(carpeta_pag, "Lecturas web"),
            })

        for tag in soup.find_all('a', href=True):
            procesar(tag['href'].replace('&amp;', '&').strip(), tag.get_text(" ", strip=True))
        for tag in soup.find_all(['iframe', 'video', 'source', 'embed'], src=True):
            procesar(tag['src'].replace('&amp;', '&').strip(), tag.get('title') or "")
        # URLs escritas como texto (p. ej. bibliografía): "…disponible en http://sitio.com/articulo."
        for u in re.findall(r'https?://[^\s"\'<>\\]+', soup.get_text(" ")):
            procesar(u.rstrip('.,;:)]}'), "")

    def _inspeccionar(self, url):
        resp = self._get(url, stream=True, timeout=25, allow_redirects=True)
        try:
            ctype = (resp.headers.get('Content-Type') or '').lower()
            texto = ''
            if 'pdf' not in ctype and not ctype.startswith(('video/', 'audio/', 'application/octet')):
                data = b''
                for chunk in resp.iter_content(8192):
                    data += chunk
                    if len(data) > 300000:
                        break
                texto = data.decode(resp.encoding or 'utf-8', errors='ignore')
            return resp.status_code, str(resp.url), ctype, texto
        finally:
            resp.close()

    def _imprimir_pdf(self, url, ruta):
        """Guarda una página web como PDF usando Chrome/Edge headless (sin instalar nada extra)."""
        navegador = _buscar_navegador()
        if not navegador:
            return False, "No se encontró Chrome ni Edge para generar el PDF"
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as perfil:
            cmd = [navegador, "--headless=new", "--disable-gpu", "--no-first-run", "--no-pdf-header-footer",
                   f"--user-data-dir={perfil}", "--virtual-time-budget=20000",
                   # sin esto, Chrome intenta subir a HTTPS y BLOQUEA (ERR_BLOCKED_BY_CLIENT) los sitios solo-http
                   "--disable-features=HttpsUpgrades,HttpsFirstBalancedModeAutoEnable",
                   f"--print-to-pdf={ruta}", url]
            try:
                subprocess.run(cmd, timeout=90, capture_output=True)
            except subprocess.TimeoutExpired:
                return False, "Tiempo agotado generando el PDF"
        if os.path.exists(ruta) and os.path.getsize(ruta) > 2000:
            return True, None
        if os.path.exists(ruta):
            os.remove(ruta)
        return False, "El navegador no pudo generar el PDF"

    @staticmethod
    def _nombre_pdf(e):
        nombre = limpiar_nombre_archivo(e["titulo"])[:100].strip(" .")
        if not nombre or nombre.lower().startswith("http") or len(nombre) < 3:
            nombre = limpiar_nombre_archivo(urllib.parse.urlparse(e["url"]).path.strip('/').split('/')[-1])[:100] or "lectura"
        return nombre

    async def _rescatar_enlace_wayback(self, e):
        """Imprime a PDF la copia archivada de una página que ya no abre. Devuelve (ruta, fecha) o None."""
        async with self._sem_wayback:
            ts = await asyncio.to_thread(self._wayback_ts, e["url"])
        if not ts:
            return None
        ruta = os.path.join(e["carpeta"], self._nombre_pdf(e) + ".pdf")
        if os.path.exists(ruta) and _archivo_valido(ruta):
            return ruta, self._fecha_wayback(ts)
        ok, _ = await asyncio.to_thread(self._imprimir_pdf, f"https://web.archive.org/web/{ts}if_/{e['url']}", ruta)
        return (ruta, self._fecha_wayback(ts)) if ok else None

    async def _procesar_enlace(self, e, sem):
        async with sem:
            url, tipo = e["url"], e["tipo"]
            estado, detalle, pdf = "solo_enlace", "", None

            if tipo == "video":
                estado, detalle = "video", "Video o reunión: se deja como enlace (no se descarga)"
            elif tipo == "drive":
                estado, detalle = "solo_enlace", "Archivo/carpeta de Google Drive: se deja como enlace"
            elif tipo == "sitio":
                estado, detalle = "solo_enlace", "Portada de un sitio web: se deja como enlace"
            else:
                try:
                    st, url_final, ctype, texto = await asyncio.to_thread(self._inspeccionar, url)
                except Exception as ex:
                    st, url_final, ctype, texto = 0, url, "", ""
                    msg = str(ex)
                    if "NameResolutionError" in msg or "getaddrinfo" in msg:
                        estado, detalle = "roto", "El dominio ya no existe o no se encuentra (sitio dado de baja)"
                    elif "Timeout" in type(ex).__name__ or "timed out" in msg:
                        estado, detalle = "error_red", "El sitio no respondió a tiempo: reintentar más tarde"
                    elif "SSL" in msg or "certificate" in msg.lower():
                        # Python no completa cadenas con certificado intermedio faltante; Chrome sí (lo busca solo)
                        nombre = limpiar_nombre_archivo(e["titulo"])[:100].strip(" .")
                        if not nombre or nombre.lower().startswith("http"):
                            nombre = limpiar_nombre_archivo(urllib.parse.urlparse(url).path.strip('/').split('/')[-1])[:100] or "lectura"
                        ruta_ssl = os.path.join(e["carpeta"], nombre + ".pdf")
                        ok_ssl, _ = await asyncio.to_thread(self._imprimir_pdf, url, ruta_ssl)
                        if ok_ssl:
                            estado, pdf, detalle = "pdf_guardado", ruta_ssl, "Guardado con Chrome (Python no verifica su certificado, el navegador sí)"
                        else:
                            estado, detalle = "error_red", "Problema con el certificado de seguridad del sitio: abrir a mano"
                    else:
                        estado, detalle = "error_red", f"No se pudo abrir: {type(ex).__name__}"
                else:
                    # Los acortadores (bit.ly...) pueden esconder un video o un archivo: se mira el destino final
                    host_final = (urllib.parse.urlparse(url_final or url).hostname or "").lower()
                    # Si el texto del enlace es la propia URL, usar el <title> real de la página
                    if e["titulo"].lower().startswith(("http://", "https://")) and texto:
                        mt = re.search(r'<title[^>]*>(.*?)</title>', texto, re.IGNORECASE | re.DOTALL)
                        if mt and mt.group(1).strip():
                            e = {**e, "titulo": " ".join(html_lib.unescape(mt.group(1)).split())}
                    nombre_pdf = limpiar_nombre_archivo(e["titulo"])[:100].strip(" .") or "lectura"
                    if nombre_pdf.lower().startswith(("http", )) or len(nombre_pdf) < 3:
                        nombre_pdf = limpiar_nombre_archivo(urllib.parse.urlparse(url).path.strip('/').split('/')[-1])[:100] or "lectura"
                    ruta_pdf = os.path.join(e["carpeta"], nombre_pdf + ".pdf")
                    if any(_host_es(host_final, h) for h in HOSTS_VIDEO):
                        estado, detalle = "video", f"Es un video (el enlace corto redirige a {host_final}): se deja como enlace"
                        e = {**e, "url": url_final or url}
                    elif any(_host_es(host_final, h) for h in HOSTS_DRIVE):
                        estado, detalle = "solo_enlace", "Redirige a Google Drive: se deja como enlace"
                    elif st in (404, 410):
                        estado, detalle = "roto", f"Enlace roto o dado de baja (HTTP {st})"
                    elif st in (401, 403) or es_pagina_bloqueo(texto, st):
                        estado, detalle = "bloqueado", f"El sitio bloquea descargas automáticas (HTTP {st}): abrir a mano"
                    elif st >= 500:
                        estado, detalle = "error_red", f"Error del servidor del sitio (HTTP {st})"
                    elif st != 200:
                        estado, detalle = "error_red", f"Respuesta inesperada (HTTP {st})"
                    elif ctype.startswith(("video/", "audio/")):
                        estado, detalle = "video", f"Contenido multimedia ({ctype}): se deja como enlace"
                    elif os.path.exists(ruta_pdf) and _archivo_valido(ruta_pdf):
                        estado, pdf, detalle = "pdf_guardado", ruta_pdf, "PDF ya existía"
                    elif "pdf" in ctype:
                        res, _, _ = await asyncio.to_thread(self._descargar_externo, url, ruta_pdf, None)
                        if res == "ok":
                            pdf = self.meta.pop(ruta_pdf, {}).get("ruta", ruta_pdf)
                            estado, detalle = "pdf_guardado", "El enlace era un PDF: descargado"
                        else:
                            estado, detalle = "error_red", "El enlace es un PDF pero no se pudo descargar"
                    else:
                        ok, motivo = await asyncio.to_thread(self._imprimir_pdf, url_final or url, ruta_pdf)
                        if ok:
                            estado, pdf, detalle = "pdf_guardado", ruta_pdf, "Página web guardada como PDF"
                        else:
                            estado, detalle = "solo_enlace", f"No se pudo guardar como PDF ({motivo}); queda el enlace"

            if tipo == "web" and estado in ("roto", "bloqueado", "error_red"):
                try:
                    rescate = await self._rescatar_enlace_wayback(e)
                except Exception:
                    rescate = None
                if rescate:
                    pdf = rescate[0]
                    detalle = f"{detalle}. Recuperado de una copia en Wayback Machine del {rescate[1]}"
                    estado = "pdf_archivado"

            res = {**e, "estado": estado, "detalle": detalle, "pdf": pdf}
            await self.emit("link", detalle, {k: res.get(k) for k in
                                              ("titulo", "url", "tipo", "estado", "pdf", "pagina", "pagina_url")})
            return res

    async def procesar_enlaces_web(self, ruta_materia):
        if not self.enlaces:
            return
        await self.emit("scan", f"Revisando {len(self.enlaces)} enlaces web/videos...")
        await self.emit("links_start", f"{len(self.enlaces)} enlaces", {"total": len(self.enlaces)})
        sem = asyncio.Semaphore(3)  # Chrome es pesado: pocos a la vez
        resultados = await asyncio.gather(*[self._procesar_enlace(e, sem) for e in self.enlaces])
        try:
            self._escribir_enlaces_md(ruta_materia, resultados)
            await self.emit("scan", "Resumen guardado: «Enlaces de lecturas.md»")
        except Exception as ex:
            await self.emit("scan", f"No se pudo escribir el resumen de enlaces: {ex}")

    def _escribir_enlaces_md(self, ruta_materia, resultados):
        etiquetas = {"pdf_guardado": "PDF guardado", "pdf_archivado": "PDF de copia archivada", "solo_enlace": "Solo enlace", "video": "Video",
                     "roto": "ROTO / dado de baja", "bloqueado": "Bloqueado (abrir a mano)", "error_red": "Error"}
        por_pagina = {}
        for r in resultados:
            por_pagina.setdefault((r["pagina"], r["pagina_url"]), []).append(r)
        lineas = ["# Enlaces y lecturas web", ""]
        for (pagina, purl), items in por_pagina.items():
            lineas.append(f"## {pagina}")
            if purl:
                lineas.append(f"Página de origen: {purl}")
            lineas.append("")
            for r in items:
                linea = f"- **[{etiquetas.get(r['estado'], r['estado'])}]** [{r['titulo']}]({r['url']})"
                if r.get("pdf"):
                    linea += f" → `{os.path.relpath(r['pdf'], ruta_materia)}`"
                if r.get("detalle"):
                    linea += f" — {r['detalle']}"
                lineas.append(linea)
            lineas.append("")
        with open(os.path.join(ruta_materia, "Enlaces de lecturas.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(lineas))
