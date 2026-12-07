"""Cliente async mínimo de la API de Canvas.

Reemplaza a `canvasapi` (síncrono, una consulta a la vez en hilos) por consultas en paralelo con:
- paginación automática por cabecera Link,
- reintentos con espera creciente (429, 5xx, "Rate Limit Exceeded" y errores de red),
- límite de concurrencia para no saturar a Canvas,
- autenticación por token (Bearer) o por cookies de sesión atadas al dominio de Canvas.
"""
import asyncio
import random
import urllib.parse

import aiohttp
from yarl import URL

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36")


class CanvasError(Exception):
    def __init__(self, status, detalle, url=""):
        super().__init__(f"HTTP {status}: {detalle}" if status else str(detalle))
        self.status = status
        self.detalle = detalle
        self.url = url


class CanvasAPI:
    def __init__(self, base_url, api_key=None, cookies=None, concurrencia=8, max_reintentos=5, escala_espera=1.0):
        self.base = base_url.rstrip("/")
        self._host = urllib.parse.urlparse(self.base).hostname
        self.api_key = api_key
        self.cookies = cookies or {}
        self.max_reintentos = max_reintentos
        self.escala_espera = escala_espera  # 1.0 en producción; 0 en los tests para no esperar
        self._concurrencia = concurrencia
        self.session = None
        self._sem = None

    async def __aenter__(self):
        headers = {"User-Agent": USER_AGENT}
        jar = None
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        else:
            # Las cookies solo viajan al dominio de Canvas (nunca a otros hosts)
            jar = aiohttp.CookieJar()
            jar.update_cookies(self.cookies, response_url=URL(self.base))
        self.session = aiohttp.ClientSession(
            headers=headers, cookie_jar=jar, timeout=aiohttp.ClientTimeout(total=60)
        )
        self._sem = asyncio.Semaphore(self._concurrencia)
        return self

    async def __aexit__(self, *exc):
        if self.session:
            await self.session.close()

    def _url(self, ruta):
        return ruta if ruta.startswith("http") else self.base + ruta

    async def _pedir(self, url, params=None):
        """GET con reintentos. Devuelve (json, links_de_paginación)."""
        ultimo = None
        for intento in range(self.max_reintentos + 1):
            espera = min(2 ** intento, 30) * self.escala_espera
            try:
                async with self._sem:
                    async with self.session.get(url, params=params) as resp:
                        if resp.status == 200:
                            return await resp.json(content_type=None), resp.links
                        cuerpo = (await resp.text())[:300]
                        limite = resp.status == 403 and "rate limit" in cuerpo.lower()
                        if resp.status == 429 or resp.status >= 500 or limite:
                            ultimo = CanvasError(resp.status, cuerpo or "reintentable", str(url))
                            retry_after = resp.headers.get("Retry-After")
                            if retry_after and retry_after.replace(".", "", 1).isdigit():
                                espera = max(espera, float(retry_after) * self.escala_espera)
                        else:
                            raise CanvasError(resp.status, cuerpo, str(url))
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                ultimo = CanvasError(0, f"{type(e).__name__}: {e}", str(url))
            if intento < self.max_reintentos:
                await asyncio.sleep(espera + random.random() * self.escala_espera)  # jitter: evita reintentos sincronizados
        raise ultimo

    async def get_json(self, ruta, params=None):
        data, _ = await self._pedir(self._url(ruta), params)
        return data

    async def get_paginado(self, ruta, params=None):
        """Sigue rel="next" hasta el final y devuelve la lista completa."""
        resultados = []
        url, params = self._url(ruta), params
        while url:
            data, links = await self._pedir(url, params)
            if isinstance(data, list):
                resultados.extend(data)
            elif data:
                resultados.append(data)
            siguiente = links.get("next")
            url, params = None, None
            if siguiente:
                nxt = siguiente["url"]
                if nxt.host == self._host:  # no seguir enlaces a otros hosts (filtraría credenciales)
                    url = nxt
        return resultados
