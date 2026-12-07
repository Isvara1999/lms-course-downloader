"""Seguridad del servidor local: solo debe atender tráfico local y de la extensión."""
import pytest
from fastapi.testclient import TestClient

import main

EXTENSION = "chrome-extension://" + "a" * 32


@pytest.fixture
def cliente():
    main.sesion_canvas.update({"cookies": {}, "nombre": None})
    return TestClient(main.app, base_url="http://localhost")


def test_acepta_peticiones_locales(cliente):
    r = cliente.get("/api/session")
    assert r.status_code == 200 and r.json() == {"connected": False, "name": None}


@pytest.mark.parametrize("host", ["evil.example.com", "localhost.evil.com", "192.168.1.5"])
def test_rechaza_host_ajeno_anti_dns_rebinding(cliente, host):
    r = cliente.get("/api/session", headers={"Host": host})
    assert r.status_code == 400


@pytest.mark.parametrize("origen", ["https://evil.example.com", "null", "http://localhost.evil.com"])
def test_rechaza_origen_ajeno_anti_csrf(cliente, origen):
    r = cliente.post("/api/session", headers={"Origin": origen}, json={"cookies": "canvas_session=x"})
    assert r.status_code == 403
    assert main.sesion_canvas["cookies"] == {}  # no se guardó nada


def test_acepta_origen_de_la_app_y_de_la_extension(cliente):
    for origen in ("http://localhost:8000", "http://127.0.0.1:8000", EXTENSION):
        assert cliente.get("/api/session", headers={"Origin": origen}).status_code == 200


def test_cors_no_es_abierto(cliente):
    r = cliente.get("/api/session", headers={"Origin": EXTENSION})
    assert r.headers.get("access-control-allow-origin") == EXTENSION  # solo ese origen, nunca "*"


def test_sesion_sin_cookie_de_canvas_se_rechaza(cliente):
    r = cliente.post("/api/session", json={"cookies": "otra=cosa"})
    assert r.status_code == 400 and "canvas_session" in r.json()["detail"]


def test_cursos_sin_sesion_ni_token_da_401(cliente):
    assert cliente.get("/api/courses").status_code == 401


def test_config_expone_la_url_configurada(cliente):
    r = cliente.get("/api/config")
    assert r.status_code == 200 and r.json()["configurado"] is True and r.json()["canvas_url"].startswith("http")


def test_el_frontend_se_sirve_desde_el_mismo_origen(cliente):
    r = cliente.get("/")
    assert r.status_code == 200 and "LMS Course Downloader" in r.text
