"""Memoria entre corridas (SQLite): qué se descargó, de dónde y cuándo.

Permite (a) no repetir descargas aunque el archivo se llame distinto, y
(b) avisar "esto antes funcionaba y ahora da error" (probablemente lo dieron de baja).
Se guarda en %LOCALAPPDATA% (no en OneDrive, para evitar bloqueos de sincronización).
"""
import os
import sqlite3
import threading
import time

RUTA_DB = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "lms-course-downloader", "manifiesto.db"
)


class Manifiesto:
    def __init__(self, ruta=None):
        ruta = ruta or RUTA_DB
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(ruta, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("""
            CREATE TABLE IF NOT EXISTS descargas (
                curso_id INTEGER NOT NULL,
                url TEXT NOT NULL,
                ruta TEXT,
                tamano INTEGER,
                sha256 TEXT,
                estado TEXT,
                http TEXT,
                error TEXT,
                origen TEXT,
                primer_ok REAL,
                ultimo_ok REAL,
                ultimo_intento REAL,
                PRIMARY KEY (curso_id, url)
            )""")
        self._db.commit()

    def obtener(self, curso_id, url):
        with self._lock:
            fila = self._db.execute(
                "SELECT * FROM descargas WHERE curso_id=? AND url=?", (curso_id, url)
            ).fetchone()
        return dict(fila) if fila else None

    def registrar_ok(self, curso_id, url, ruta, tamano, sha256, origen=""):
        ahora = time.time()
        with self._lock:
            self._db.execute("""
                INSERT INTO descargas (curso_id, url, ruta, tamano, sha256, estado, http, error, origen,
                                       primer_ok, ultimo_ok, ultimo_intento)
                VALUES (?, ?, ?, ?, ?, 'ok', NULL, NULL, ?, ?, ?, ?)
                ON CONFLICT(curso_id, url) DO UPDATE SET
                    ruta=excluded.ruta, tamano=excluded.tamano, sha256=excluded.sha256, estado='ok',
                    http=NULL, error=NULL, origen=excluded.origen, ultimo_ok=excluded.ultimo_ok,
                    ultimo_intento=excluded.ultimo_intento,
                    primer_ok=COALESCE(descargas.primer_ok, excluded.primer_ok)
            """, (curso_id, url, ruta, tamano, sha256, origen, ahora, ahora, ahora))
            self._db.commit()

    def registrar_error(self, curso_id, url, http, error, origen=""):
        """Guarda el fallo SIN borrar la info del último éxito (para saber que antes funcionaba)."""
        ahora = time.time()
        with self._lock:
            self._db.execute("""
                INSERT INTO descargas (curso_id, url, estado, http, error, origen, ultimo_intento)
                VALUES (?, ?, 'error', ?, ?, ?, ?)
                ON CONFLICT(curso_id, url) DO UPDATE SET
                    estado='error', http=excluded.http, error=excluded.error,
                    origen=excluded.origen, ultimo_intento=excluded.ultimo_intento
            """, (curso_id, url, str(http) if http is not None else None, error, origen, ahora))
            self._db.commit()
