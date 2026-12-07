"""Lógica de la interfaz que se puede probar sin navegador (se ejecuta con Node; se omite si no está instalado)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parent.parent / "frontend" / "app.js"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js no está instalado")

HARNESS = """
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const f = src.slice(src.indexOf('function diagnostico('), src.indexOf('const ESTADOS_LINK'));
const diagnostico = new Function(f + '; return diagnostico;')();
const casos = JSON.parse(process.argv[2]);
console.log(JSON.stringify(casos.map(c => diagnostico(...c))));
"""


def diagnosticos(*casos):
    r = subprocess.run([NODE, "-e", HARNESS, str(APP_JS), json.dumps(casos)], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(r.stdout)


def test_un_404_conserva_el_aviso_de_que_antes_funcionaba():
    """Regresión: la cadena de condiciones sobrescribía el aviso en vez de acumularlo."""
    (texto,) = diagnosticos(["Link roto (404)", "404", {}, "2026-11-18"])
    assert "SÍ se descargó bien el 2026-11-18" in texto and "ya no existe" in texto


def test_contenido_invalido_no_se_confunde_con_un_bloqueo_antibots():
    """Regresión: el texto del error ("...página de error o de bloqueo") activaba el diagnóstico de anti-bots."""
    (texto,) = diagnosticos(["El servidor devolvió algo que no es un PDF (probablemente una página de error o de bloqueo)", "invalido", {}])
    assert "no es el archivo esperado" in texto and "anti-bots" not in texto


def test_bloqueo_real_y_errores_de_red():
    bloqueo, dns, servidor = diagnosticos(
        ["El sitio devolvió una página de bloqueo anti-bots", "bloqueo", {}],
        ["HTTPSConnectionPool: Max retries exceeded ... getaddrinfo failed", "red", {}],
        ["HTTP 502", "http", {}],
    )
    assert "anti-bots" in bloqueo and "No se pudo conectar" in dns and "Error del servidor" in servidor


def test_una_ruta_deducida_por_patron_lo_advierte():
    (texto,) = diagnosticos(["HTTP 403", "http", {"como": "GENERADO por patrón"}])
    assert "rechazó el acceso" in texto and "se dedujo por patrón" in texto
