"""Utilidades puras (sin red ni estado) compartidas por el núcleo y por los adaptadores."""
import re
import urllib.parse

EXT_VIDEO = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v")
EXT_DOCS = (".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".zip", ".rar", ".epub", ".txt", ".csv")
EXT_AUDIO = (".mp3", ".m4a", ".wav")


def limpiar_nombre_archivo(nombre):
    nombre = urllib.parse.unquote_plus(nombre)  # "%20" y "+" -> espacio
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', nombre)[:200]


def es_pagina_bloqueo(texto, status):
    """¿Una respuesta 200 es en realidad una página de desafío anti-bots (y no el contenido pedido)?
    Solo se DETECTA para no guardarla como si fuera el archivo; no se intenta eludir."""
    if status != 200:
        return False
    indicadores = ["just a moment", "checking your browser", "enable javascript", "cf-browser-verification"]
    texto_lower = texto.lower()
    return any(i in texto_lower for i in indicadores) and len(texto) < 20000
