"""La demo (`demo/demo.py`) es una promesa del README ("pruébalo en un minuto"): aquí se arranca de verdad,
en un proceso aparte, y se comprueba de punta a punta. Corre igual en Linux y en Windows (el CI lo ejecuta en ambos)."""
import json
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import pytest
import requests

RAIZ = Path(__file__).resolve().parent.parent
PUERTO = 18866


@pytest.fixture(scope="module")
def demo():
    with tempfile.TemporaryFile() as errores:
        proc = subprocess.Popen([sys.executable, str(RAIZ / "demo" / "demo.py"), "--sin-navegador", "--puerto", str(PUERTO)],
                                stdout=subprocess.DEVNULL, stderr=errores)
        base = f"http://localhost:{PUERTO}"
        try:
            for _ in range(120):
                if proc.poll() is not None:
                    errores.seek(0)
                    pytest.fail("la demo terminó al arrancar:\n" + errores.read().decode("utf-8", "replace")[-800:])
                try:
                    if requests.get(base + "/api/session", timeout=2).ok:
                        break
                except requests.RequestException:
                    time.sleep(0.5)
            else:
                pytest.fail("la demo no arrancó a tiempo")
            yield base
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


def test_la_demo_lista_los_cursos_de_ejemplo(demo):
    cursos = requests.get(demo + "/api/courses", timeout=10).json()["courses"]
    assert len(cursos) == 3 and all("(ejemplo)" in c["name"] for c in cursos)


def test_la_demo_descarga_explica_los_errores_y_clasifica_los_enlaces(demo):
    job = requests.post(demo + "/api/start", params={"course_id": 101}, timeout=10).json()["job_id"]
    eventos = []
    with requests.get(f"{demo}/api/stream/{job}", stream=True, timeout=90) as r:
        for linea in r.iter_lines(decode_unicode=True):
            if linea and linea.startswith("data: "):
                e = json.loads(linea[6:])
                eventos.append(e)
                if e["type"] in ("done", "error"):
                    break

    assert eventos[-1]["type"] == "done"
    assert sum(e["type"] == "file_ok" for e in eventos) == 3
    errores = {e["data"]["name"]: e["data"]["error_type"] for e in eventos if e["type"] == "file_error"}
    assert errores == {"Anexo retirado por la cátedra.pdf": "404", "Presentación (copia dañada).pdf": "invalido"}
    enlaces = Counter(e["data"]["estado"] for e in eventos if e["type"] == "link")
    assert enlaces == {"video": 1, "bloqueado": 1, "pdf_guardado": 1, "pdf_archivado": 1, "solo_enlace": 2}

    # los mensajes no deben revelar rutas del equipo donde corre la demo
    texto = json.dumps(eventos)
    assert "lms_demo_" not in texto and str(Path.home()) not in texto.replace("\\\\", "\\")
