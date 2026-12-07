"""Escritura atómica, validación de contenido y utilidades de nombres/URLs."""
import pytest

import scraper as S


# --- escritura atómica ------------------------------------------------------
def test_pdf_valido_se_guarda_y_no_deja_part(tmp_path):
    destino = tmp_path / "a.pdf"
    ok, motivo, sha, total = S._escribir_atomico(str(destino), [b"%PDF-1.7 hola", b" mundo"])
    assert ok and motivo is None and total == 19 and len(sha) == 64
    assert destino.exists() and not (tmp_path / "a.pdf.part").exists()


@pytest.mark.parametrize("nombre,contenido,fragmento", [
    ("b.pdf", b"<!DOCTYPE html><html>error</html>", "no es un PDF"),
    ("c.pdf", b"", "vacío"),
    ("d.docx", b"<html>login</html>", "HTML"),
])
def test_contenido_invalido_se_rechaza_sin_dejar_archivos(tmp_path, nombre, contenido, fragmento):
    destino = tmp_path / nombre
    ok, motivo, _, _ = S._escribir_atomico(str(destino), [contenido])
    assert not ok and fragmento in motivo
    assert not destino.exists() and not (tmp_path / (nombre + ".part")).exists()


def test_descarga_incompleta_se_detecta(tmp_path):
    destino = tmp_path / "e.pdf"
    ok, motivo, _, _ = S._escribir_atomico(str(destino), [b"%PDF-1.4 xx"], esperado=1000)
    assert not ok and "incompleta" in motivo and not destino.exists()


def test_corte_de_red_no_deja_archivo_a_medias(tmp_path):
    def generador():
        yield b"%PDF-1.4 parte 1"
        raise ConnectionError("se cortó la red")

    destino = tmp_path / "f.pdf"
    with pytest.raises(ConnectionError):
        S._escribir_atomico(str(destino), generador())
    assert not destino.exists() and not (tmp_path / "f.pdf.part").exists()


def test_archivo_valido(tmp_path):
    bueno, malo, vacio = tmp_path / "ok.pdf", tmp_path / "mal.pdf", tmp_path / "vacio.pdf"
    bueno.write_bytes(b"%PDF-1.4 contenido")
    malo.write_bytes(b"<html>no soy pdf</html>")
    vacio.write_bytes(b"")
    assert S._archivo_valido(str(bueno))
    assert not S._archivo_valido(str(malo))
    assert not S._archivo_valido(str(vacio))
    assert not S._archivo_valido(str(tmp_path / "no_existe.pdf"))


# --- nombres y URLs ---------------------------------------------------------
def test_limpiar_nombre_archivo():
    assert S.limpiar_nombre_archivo("TP1+-+Enunciado%20de+la+actividad.pdf") == "TP1 - Enunciado de la actividad.pdf"
    assert "/" not in S.limpiar_nombre_archivo("a/b\\c:d.pdf")


def test_clave_url_trata_como_iguales_las_variantes_de_un_recurso():
    a = S._clave_url("https://visor.example/canvas/G/c/L6/M2L2.pdf?x=1")
    b = S._clave_url("http://visor.example/canvas/G/c/L6/m2l2.pdf")
    assert a == b
    # los parámetros de Google Drive SÍ identifican el archivo
    d1 = S._clave_url("https://drive.google.com/uc?export=download&id=AAA")
    d2 = S._clave_url("https://drive.google.com/uc?export=download&id=BBB")
    assert d1 != d2


def test_tls_verifica_certificados():
    """No se debe desactivar la verificación: solo se quita el modo estricto de Python 3.13+."""
    import ssl
    ctx = S._contexto_ssl()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    assert not ctx.verify_flags & ssl.VERIFY_X509_STRICT
