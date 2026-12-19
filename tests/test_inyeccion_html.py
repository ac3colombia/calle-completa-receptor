"""HTML injection: client fields and coordinator filters must be rejected or escaped."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from tests.conftest import aceptar, subir

CAMPOS_CLIENTE = ("fecha", "tipo_pregunta", "tipo_objeto", "id_objeto", "respuesta")
CARGA_SCRIPT = "<script>alert(1)</script>"
FILTRO_XSS = '"><script>alert(1)</script>'


def _entrar_coord(cliente, codigo: str):
    inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    return cliente.get(f"/coordinacion/retorno?code={codigo}&state={estado}", follow_redirects=False)


def test_foto_script_en_campos_rechazada_o_escapada(cliente):
    aceptar(cliente)
    login = _entrar_coord(cliente, "codigo-coord")
    assert login.status_code == 302

    for campo in CAMPOS_CLIENTE:
        respuesta = subir(cliente, **{campo: CARGA_SCRIPT})
        if respuesta.status_code == 200:
            foto_id = respuesta.json()["id"]
            vista = cliente.get(f"/coordinacion/fotos/{foto_id}")
            assert vista.status_code == 200
            assert CARGA_SCRIPT not in vista.text
            assert "&lt;script&gt;" in vista.text
            listado = cliente.get("/coordinacion")
            assert listado.status_code == 200
            assert CARGA_SCRIPT not in listado.text
        else:
            assert respuesta.status_code == 400, respuesta.text
            listado = cliente.get("/coordinacion")
            assert CARGA_SCRIPT not in listado.text

    filtro = cliente.get("/coordinacion", params={"fecha_desde": FILTRO_XSS})
    assert filtro.status_code == 200
    assert FILTRO_XSS not in filtro.text
    assert "<script>" not in filtro.text
    politica = filtro.headers.get("content-security-policy", "")
    assert "default-src 'self'" in politica
