"""Coordinators can see that a trace exists and download it. Others cannot."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from tests.conftest import aceptar
from tests.test_trazas import subir_traza


def _entrar_coord(cliente, codigo: str):
    inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    return cliente.get(f"/coordinacion/retorno?code={codigo}&state={estado}", follow_redirects=False)


def test_no_coordinador_traza_403(cliente):
    aceptar(cliente)
    traza_id = subir_traza(cliente).json()["id"]
    rechazo = _entrar_coord(cliente, "codigo-ajeno")
    assert rechazo.status_code == 403
    vista = cliente.get(f"/coordinacion/trazas/{traza_id}")
    assert vista.status_code == 401
    archivo = cliente.get(f"/coordinacion/trazas/{traza_id}/archivo")
    assert archivo.status_code == 401


def test_coordinacion_ve_y_descarga_traza(cliente):
    aceptar(cliente)
    traza_id = subir_traza(cliente, fecha="2026-12-18").json()["id"]
    subir_traza(cliente, fecha="2026-01-01")
    login = _entrar_coord(cliente, "codigo-coord")
    assert login.status_code == 302
    pagina = cliente.get(
        "/coordinacion?fecha_desde=2026-12-01&fecha_hasta=2026-12-31&lat_min=4&lat_max=5&lon_min=-75&lon_max=-74"
    )
    assert pagina.status_code == 200
    assert f"/coordinacion/trazas/{traza_id}" in pagina.text
    assert "Trazas" in pagina.text
    assert "2026-01-01" not in pagina.text
    vista = cliente.get(f"/coordinacion/trazas/{traza_id}")
    assert vista.status_code == 200
    assert "Descargar GPX" in vista.text
    assert "Puntos:" in vista.text
    archivo = cliente.get(f"/coordinacion/trazas/{traza_id}/archivo")
    assert archivo.status_code == 200
    assert archivo.headers["content-type"].startswith("application/gpx+xml")
    assert b"<trkpt" in archivo.content
    assert b"secreto-de-la-persona" not in archivo.content
    conexion = __import__("sqlite3").connect(cliente.entorno["config"].ruta_sqlite)
    acciones = [fila[0] for fila in conexion.execute("SELECT accion FROM auditoria").fetchall()]
    conexion.close()
    assert "ver_traza" in acciones
    assert "descargar_traza" in acciones
    csrf = re.search(r'name="csrf" value="([^"]+)"', pagina.text)
    assert csrf


def test_supresion_procesado_oculta_traza(entorno):
    from fastapi.testclient import TestClient

    from receptor.main import crear_app
    from tests.conftest import auth

    config = entorno["config"].__class__(**{**entorno["config"].__dict__, "supresion_modo": "procesado"})
    app = crear_app(config)
    with TestClient(app) as cliente:
        cliente.entorno = entorno
        aceptar(cliente)
        traza_id = subir_traza(cliente).json()["id"]
        respuesta = cliente.delete("/v1/mis-datos", headers=auth())
        assert respuesta.status_code == 200
        assert respuesta.json()["trazas_marcadas"] == 1
        _entrar_coord(cliente, "codigo-coord")
        lista = cliente.get("/coordinacion")
        assert f"/coordinacion/trazas/{traza_id}" not in lista.text
        assert cliente.get(f"/coordinacion/trazas/{traza_id}").status_code == 404
        assert cliente.get(f"/coordinacion/trazas/{traza_id}/archivo").status_code == 404
