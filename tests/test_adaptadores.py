"""Mecanismo de adaptadores: el núcleo es genérico y delega en adaptadores opcionales lo específico de un sitio.
Aquí se usa un adaptador FALSO; no hay ninguna institución real en estas pruebas."""
import asyncio
import os

import pytest

import scraper as S
from adaptadores import Adaptador, cargar_adaptadores

HOST = "lecturas.example.test"


class Falso(Adaptador):
    """Reconoce un sitio inventado y le pone sus propias reglas."""
    llamadas = []

    @classmethod
    def activo(cls, cfg):
        return bool(cfg.get("host"))

    @property
    def hosts_ignorados(self):
        return (HOST,)

    def reconoce(self, url):
        return HOST in url

    def variantes(self, url):
        base, nombre = url.rsplit("/", 1)
        return [url, f"{base}/alterna.pdf"] if self.reconoce(url) else [url]  # otro nombre para el mismo archivo

    def limpiar_nombre(self, nombre):
        return nombre.removeprefix("id123-")

    async def tareas_desde_url(self, url, ruta_base, ctx):
        Falso.llamadas.append(url)
        ruta = self.sc.ruta_sin_conflicto(os.path.join(ruta_base, "Falso", "lectura.pdf"))
        return [(f"https://{HOST}/descargas/lectura.pdf", ruta, None, url)]


@pytest.fixture
def scraper(monkeypatch):
    Falso.llamadas = []
    monkeypatch.setattr(S, "ADAPTADORES_DISPONIBLES", [("falso", Falso, {"host": HOST})])
    return S.CanvasScraper(cookies={"canvas_session": "x"}, event_queue=asyncio.Queue())


def test_el_nucleo_sin_adaptadores_no_conoce_ningun_sitio_concreto(monkeypatch):
    monkeypatch.setattr(S, "ADAPTADORES_DISPONIBLES", [])
    s = S.CanvasScraper(cookies={"canvas_session": "x"}, event_queue=asyncio.Queue())
    assert s.adaptadores == [] and s._adaptador_de(f"https://{HOST}/x.pdf") is None
    assert s._variantes("https://a.example/X.pdf") == ["https://a.example/X.pdf"]
    assert s._limpiar_nombre_url("id123-a.pdf", "https://a.example/") == "id123-a.pdf"


def test_variantes_nombres_y_get_vienen_del_adaptador(scraper, monkeypatch):
    url = f"https://{HOST}/c/Lectura.PDF"
    assert scraper._adaptador_de(url) is not None
    assert scraper._variantes(url) == [url, f"https://{HOST}/c/alterna.pdf"]
    assert scraper._limpiar_nombre_url("id123-a.pdf", url) == "a.pdf"

    pedidas = []
    monkeypatch.setattr(Falso, "get", lambda self, u, **kw: pedidas.append(u) or "RESPUESTA")
    assert scraper._get(url) == "RESPUESTA" and pedidas == [url]


def test_un_archivo_ya_bajado_con_otra_variante_de_nombre_se_reconoce(scraper, tmp_path):
    (tmp_path / "alterna.pdf").write_bytes(b"%PDF-1.4 ok")  # el archivo se guardó antes con la otra variante
    url = f"https://{HOST}/c/Lectura.PDF"
    assert scraper._ubicar_existente(url, str(tmp_path / "Lectura.PDF"), None) == str(tmp_path / "alterna.pdf")


def test_los_hosts_del_adaptador_no_se_tratan_como_enlaces_genericos(scraper, tmp_path):
    from bs4 import BeautifulSoup
    html = f'<a href="https://{HOST}/algo">del adaptador</a><a href="https://otro.example.org/articulo">genérico</a>'
    scraper._registrar_enlaces(BeautifulSoup(html, "html.parser"), str(tmp_path), "P", {"pagina": "P"}, [])
    assert [e["url"] for e in scraper.enlaces] == ["https://otro.example.org/articulo"]


def test_los_iframes_y_enlaces_de_un_sitio_adaptado_los_resuelve_el_adaptador(scraper, tmp_path):
    html = (f'<iframe src="https://{HOST}/visor/L1/"></iframe>'
            f'<a href="https://{HOST}/visor/L2/">otro</a>')
    tareas = asyncio.run(scraper.extraer_tareas_de_html(html, str(tmp_path), "Página", "https://canvas/x"))
    assert Falso.llamadas == [f"https://{HOST}/visor/L1/", f"https://{HOST}/visor/L2/"]
    assert len(tareas) == 2 and all(t[0] == f"https://{HOST}/descargas/lectura.pdf" for t in tareas)


# --- carga de adaptadores desde una carpeta ---------------------------------------------------
def test_carga_solo_adaptadores_activos_y_tolera_los_rotos(tmp_path):
    (tmp_path / "bueno.py").write_text(
        "from adaptadores import Adaptador\n"
        "class A(Adaptador):\n    pass\n"
        "ADAPTADOR = A\n", encoding="utf-8")
    (tmp_path / "roto.py").write_text("esto no es python valido(", encoding="utf-8")
    (tmp_path / "_privado.py").write_text("ADAPTADOR = None", encoding="utf-8")

    cargados = cargar_adaptadores({"bueno": {"x": 1}}, tmp_path)
    assert [n for n, _, _ in cargados] == ["bueno"]               # el roto se omite sin romper la app
    assert cargar_adaptadores({}, tmp_path) == []                  # sin configuración, un adaptador no se activa
    assert cargar_adaptadores({"bueno": {"x": 1}}, tmp_path / "no_existe") == []


# --- reintento alterno ante bloqueos -----------------------------------------------------------
class _Resp:
    def __init__(self, status):
        self.status_code = status
        self.cerrada = False

    def close(self):
        self.cerrada = True


class Reintenta(Adaptador):
    def reconoce(self, url):
        return False

    def reintentar(self, url, **kw):
        return "ALTERNA"


def _scraper_con(monkeypatch, adaptadores):
    monkeypatch.setattr(S, "ADAPTADORES_DISPONIBLES", [(n, c, {"x": 1}) for n, c in adaptadores])
    return S.CanvasScraper(cookies={"canvas_session": "x"}, event_queue=asyncio.Queue())


def test_sin_adaptadores_un_bloqueo_se_devuelve_tal_cual_sin_reintentar(monkeypatch):
    s = _scraper_con(monkeypatch, [])
    llamadas = []
    monkeypatch.setattr(s.http, "get", lambda url, **kw: llamadas.append(url) or _Resp(403))
    r = s._get("https://sitio.example/x.pdf")
    assert r.status_code == 403 and len(llamadas) == 1 and not r.cerrada


def test_con_adaptador_un_bloqueo_usa_el_reintento_y_una_respuesta_normal_no(monkeypatch):
    s = _scraper_con(monkeypatch, [("r", Reintenta)])
    bloqueada = _Resp(403)
    monkeypatch.setattr(s.http, "get", lambda url, **kw: bloqueada)
    assert s._get("https://sitio.example/x.pdf") == "ALTERNA" and bloqueada.cerrada
    ok = _Resp(200)
    monkeypatch.setattr(s.http, "get", lambda url, **kw: ok)
    assert s._get("https://sitio.example/x.pdf") is ok


def test_un_fallo_de_tls_se_propaga_si_nadie_lo_reintenta(monkeypatch):
    import requests
    def falla(url, **kw):
        raise requests.exceptions.SSLError("certificado inválido")
    s = _scraper_con(monkeypatch, [])
    monkeypatch.setattr(s.http, "get", falla)
    with pytest.raises(requests.exceptions.SSLError):
        s._get("https://sitio.example/")
    s2 = _scraper_con(monkeypatch, [("r", Reintenta)])
    monkeypatch.setattr(s2.http, "get", falla)
    assert s2._get("https://sitio.example/") == "ALTERNA"
