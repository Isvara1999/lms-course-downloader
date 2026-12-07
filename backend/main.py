"""API local (FastAPI) de LMS Course Downloader.

Seguridad: el servidor guarda tu sesión de Canvas en memoria, así que SOLO acepta tráfico local:
- escucha en 127.0.0.1 (ver iniciar.bat),
- rechaza cualquier cabecera `Host` que no sea localhost / 127.0.0.1 (anti DNS-rebinding),
- rechaza cualquier `Origin` que no sea la propia app o la extensión (anti CSRF desde otras webs),
- no habilita CORS abierto: el frontend se sirve desde el mismo origen que la API.
"""
import asyncio
import json
import os
import re
import traceback
import urllib.parse
from pathlib import Path
from typing import Optional

import requests
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from canvas_api import CanvasError
from scraper import API_URL, HEADERS_NAVEGADOR, CanvasScraper

ORIGEN_PERMITIDO = re.compile(r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|chrome-extension://[a-p]{32})$")
FRONTEND = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI(title="LMS Course Downloader")

# Solo orígenes locales (la extensión llama con su propio origen chrome-extension://)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=ORIGEN_PERMITIDO.pattern,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["content-type", "x-canvas-token"],
)


@app.middleware("http")
async def solo_origenes_locales(request: Request, call_next):
    origen = request.headers.get("origin")
    if origen and not ORIGEN_PERMITIDO.match(origen):
        return JSONResponse({"detail": "Origen no permitido"}, status_code=403)
    return await call_next(request)


app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

active_scrapers = {}

# Sesión de Canvas enviada por la extensión local. Solo vive en memoria.
sesion_canvas = {"cookies": {}, "nombre": None}


class SesionIn(BaseModel):
    cookies: str  # cabecera "a=b; c=d"


def _parsear_cookies(header: str) -> dict:
    out = {}
    for parte in header.split(";"):
        if "=" in parte:
            k, v = parte.strip().split("=", 1)
            if k:
                out[k] = v
    return out


def _crear_scraper(api_key: Optional[str], queue: asyncio.Queue) -> CanvasScraper:
    try:
        if api_key:
            return CanvasScraper(api_key=api_key, event_queue=queue)
        if not sesion_canvas["cookies"]:
            raise HTTPException(
                status_code=401,
                detail="Sin sesión de Canvas. Inicia sesión en Canvas y usa la extensión, o pega un token.",
            )
        return CanvasScraper(cookies=sesion_canvas["cookies"], event_queue=queue)
    except ValueError as e:  # configuración incompleta
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/config")
async def configuracion():
    """La extensión pregunta aquí de qué Canvas debe leer la sesión."""
    return {"canvas_url": API_URL, "configurado": bool(API_URL)}


@app.post("/api/session")
async def guardar_sesion(body: SesionIn):
    if not API_URL:
        raise HTTPException(status_code=400, detail="Falta configurar canvas_url en backend/config.local.json")
    cookies = _parsear_cookies(body.cookies)
    if "canvas_session" not in cookies:
        raise HTTPException(status_code=400, detail="No hay cookie canvas_session. Inicia sesión en Canvas.")

    dominio = urllib.parse.urlparse(API_URL).hostname

    def verificar():
        s = requests.Session()
        for k, v in cookies.items():
            s.cookies.set(k, v, domain=dominio)
        s.headers["User-Agent"] = HEADERS_NAVEGADOR["User-Agent"]
        return s.get(f"{API_URL}/api/v1/users/self", timeout=15, allow_redirects=False)

    try:
        resp = await asyncio.to_thread(verificar)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"No se pudo contactar Canvas: {e}")
    if resp.status_code != 200:
        raise HTTPException(status_code=401, detail=f"Canvas rechazó la sesión (HTTP {resp.status_code}).")

    nombre = resp.json().get("name", "")
    sesion_canvas["cookies"] = cookies
    sesion_canvas["nombre"] = nombre
    return {"ok": True, "name": nombre}


@app.get("/api/session")
async def estado_sesion():
    return {"connected": bool(sesion_canvas["cookies"]), "name": sesion_canvas["nombre"]}


@app.get("/api/courses")
async def get_courses(x_canvas_token: Optional[str] = Header(None)):
    """El token es opcional y viaja en una cabecera (no en la URL, para que no quede en logs)."""
    try:
        scraper = _crear_scraper(x_canvas_token, asyncio.Queue())
        return {"courses": await scraper.get_courses()}
    except HTTPException:
        raise
    except CanvasError as e:
        if e.status in (401, 403):
            raise HTTPException(status_code=401, detail="Canvas rechazó la sesión o el token. Vuelve a conectar la extensión.")
        raise HTTPException(status_code=502, detail=f"Error de Canvas: {e}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/start")
async def start_scraping(course_id: int, x_canvas_token: Optional[str] = Header(None)):
    job_id = f"{course_id}_{os.urandom(4).hex()}"
    queue = asyncio.Queue()
    scraper = _crear_scraper(x_canvas_token, queue)

    async def run_scraper_task(scraper_instance, c_id, q):
        try:
            await scraper_instance.scrape_course(c_id)
        except Exception as e:
            error_details = traceback.format_exc()
            await q.put({"type": "error", "message": f"Error crítico en el proceso: {str(e)}", "data": {"traceback": error_details}})

    active_scrapers[job_id] = {
        "queue": queue,
        "task": asyncio.create_task(run_scraper_task(scraper, course_id, queue))
    }

    return {"job_id": job_id}


@app.get("/api/stream/{job_id}")
async def stream_logs(job_id: str):
    if job_id not in active_scrapers:
        raise HTTPException(status_code=404, detail="Job not found")

    queue = active_scrapers[job_id]["queue"]

    async def event_generator():
        try:
            while True:
                event = await queue.get()
                yield f"data: {json.dumps(event)}\n\n"
                if event["type"] == "done" or event["type"] == "error":
                    break
        except asyncio.CancelledError:
            pass
        finally:
            active_scrapers.pop(job_id, None)  # no acumular trabajos terminados

    return StreamingResponse(event_generator(), media_type="text/event-stream")


# El frontend se sirve desde el mismo origen que la API (http://localhost:8000). Va al final para
# que las rutas /api/* tengan prioridad.
if FRONTEND.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
