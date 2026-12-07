"""Cliente async de Canvas: paginación, reintentos, límite de velocidad y autenticación."""
import pytest
from aiohttp import web

from canvas_api import CanvasAPI, CanvasError
from conftest import PUERTO, correr, servidor


def _app():
    contador = {"flaky": 0, "rate": 0}

    async def items(req):
        p = int(req.query.get("page", 1))
        h = {}
        if p < 3:
            h["Link"] = f'<http://localhost:{PUERTO}/api/v1/items?page={p + 1}>; rel="next"'
        else:
            h["Link"] = '<http://evil.example.com/steal>; rel="next"'  # otro host: NO se debe seguir
        return web.json_response([{"id": p * 10 + i} for i in range(3)], headers=h)

    async def flaky(req):
        contador["flaky"] += 1
        if contador["flaky"] <= 2:
            return web.Response(status=429, text="slow down")
        return web.json_response({"ok": True})

    async def rate(req):
        contador["rate"] += 1
        if contador["rate"] == 1:
            return web.Response(status=403, text="403 Forbidden (Rate Limit Exceeded)")
        return web.json_response({"ok": "tras el límite"})

    async def no_encontrado(req):
        return web.Response(status=404, text="not found")

    async def eco(req):
        return web.json_response({"auth": req.headers.get("Authorization"), "cookie": req.headers.get("Cookie")})

    app = web.Application()
    app.add_routes([web.get("/api/v1/items", items), web.get("/api/v1/flaky", flaky), web.get("/api/v1/rate", rate),
                    web.get("/api/v1/nf", no_encontrado), web.get("/api/v1/eco", eco)])
    app["contador"] = contador
    return app


def test_paginacion_sigue_next_y_no_sale_del_host():
    async def caso():
        async with servidor(_app()) as base:
            async with CanvasAPI(base, cookies={"canvas_session": "x"}, escala_espera=0) as api:
                return await api.get_paginado("/api/v1/items")
    ids = [x["id"] for x in correr(caso())]
    assert ids == [10, 11, 12, 20, 21, 22, 30, 31, 32]  # 3 páginas, y no siguió a evil.example.com


def test_reintenta_429_y_limite_de_velocidad():
    async def caso():
        app = _app()
        async with servidor(app) as base:
            async with CanvasAPI(base, cookies={"canvas_session": "x"}, escala_espera=0) as api:
                a = await api.get_json("/api/v1/flaky")
                b = await api.get_json("/api/v1/rate")
        return a, b, app["contador"]
    a, b, cont = correr(caso())
    assert a == {"ok": True} and cont["flaky"] == 3      # 2 fallos + 1 acierto
    assert b == {"ok": "tras el límite"} and cont["rate"] == 2


def test_404_falla_sin_reintentar():
    async def caso():
        async with servidor(_app()) as base:
            async with CanvasAPI(base, cookies={"canvas_session": "x"}, escala_espera=0) as api:
                await api.get_json("/api/v1/nf")
    with pytest.raises(CanvasError) as e:
        correr(caso())
    assert e.value.status == 404


def test_agota_reintentos():
    async def caso():
        app = web.Application()

        async def siempre_500(req):
            return web.Response(status=500, text="boom")
        app.add_routes([web.get("/api/v1/x", siempre_500)])
        async with servidor(app) as base:
            async with CanvasAPI(base, cookies={"canvas_session": "x"}, max_reintentos=2, escala_espera=0) as api:
                await api.get_json("/api/v1/x")
    with pytest.raises(CanvasError) as e:
        correr(caso())
    assert e.value.status == 500


def test_cookie_de_sesion_y_bearer():
    async def caso():
        async with servidor(_app()) as base:
            async with CanvasAPI(base, cookies={"canvas_session": "abc"}, escala_espera=0) as api:
                por_cookie = await api.get_json("/api/v1/eco")
            async with CanvasAPI(base, api_key="TOKEN", escala_espera=0) as api:
                por_token = await api.get_json("/api/v1/eco")
        return por_cookie, por_token
    por_cookie, por_token = correr(caso())
    assert por_cookie["cookie"] == "canvas_session=abc" and por_cookie["auth"] is None
    assert por_token["auth"] == "Bearer TOKEN"
