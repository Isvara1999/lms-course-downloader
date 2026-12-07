"""Memoria entre corridas (SQLite)."""
from manifiesto import Manifiesto


def test_error_no_borra_el_ultimo_exito(tmp_path):
    m = Manifiesto(str(tmp_path / "m.db"))
    assert m.obtener(1, "host/archivo.pdf") is None

    m.registrar_ok(1, "host/archivo.pdf", "C:/x/archivo.pdf", 1234, "abc", "página X")
    fila = m.obtener(1, "host/archivo.pdf")
    assert fila["estado"] == "ok" and fila["tamano"] == 1234 and fila["ultimo_ok"] and fila["primer_ok"]

    # luego el archivo falla (p. ej. lo dieron de baja): se guarda el fallo SIN perder que antes funcionó
    m.registrar_error(1, "host/archivo.pdf", 404, "HTTP 404", "página X")
    fila = m.obtener(1, "host/archivo.pdf")
    assert fila["estado"] == "error" and fila["http"] == "404"
    assert fila["ultimo_ok"] is not None and fila["ruta"] == "C:/x/archivo.pdf"


def test_las_filas_son_por_curso(tmp_path):
    m = Manifiesto(str(tmp_path / "m.db"))
    m.registrar_ok(1, "u", "r1", 1, "a")
    assert m.obtener(2, "u") is None
