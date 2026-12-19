"""Coordinators can list, play or read, and delete voice notes. Others cannot."""

from __future__ import annotations

import io
import re
import sqlite3
import time
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from tests.conftest import aceptar, aceptar_audio, subir
from tests.test_audios import subir_audio


def _entrar_coord(cliente, codigo: str):
    inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    return cliente.get(f"/coordinacion/retorno?code={codigo}&state={estado}", follow_redirects=False)


def _csrf(cliente) -> str:
    pagina = cliente.get("/coordinacion")
    hallado = re.search(r'name="csrf" value="([^"]+)"', pagina.text)
    assert hallado, pagina.text
    return hallado.group(1)


def test_no_coordinador_audio_403(cliente, tmp_path):
    aceptar_audio(cliente)
    audio_id = subir_audio(cliente, tmp_path=tmp_path).json()["id"]
    rechazo = _entrar_coord(cliente, "codigo-ajeno")
    assert rechazo.status_code == 403
    vista = cliente.get(f"/coordinacion/audios/{audio_id}")
    assert vista.status_code == 401
    secreto = cliente.app.state.config.sesion_coord_secreto
    from itsdangerous import URLSafeSerializer

    sesion_id = "sesion-no-coord"
    cliente.app.state.sesiones_coord[sesion_id] = {
        "osm_id": 404,
        "csrf": "csrf-no-coord",
        "caduca": time.time() + 3600,
    }
    cliente.cookies.set("sesion_coord", URLSafeSerializer(secreto, salt="coord-sesion").dumps(sesion_id))
    vista_ajena = cliente.get(f"/coordinacion/audios/{audio_id}")
    assert vista_ajena.status_code == 403
    archivo = cliente.get(f"/coordinacion/audios/{audio_id}/archivo")
    assert archivo.status_code == 403


def test_coordinacion_lista_reproduce_borra_y_exporta_texto(cliente, tmp_path):
    aceptar(cliente)
    aceptar_audio(cliente)
    foto_id = subir(cliente).json()["id"]
    audio_id = subir_audio(cliente, tmp_path=tmp_path, fecha="2026-12-18").json()["id"]
    subir_audio(cliente, tmp_path=tmp_path, fecha="2026-01-01", lat="1.0", lon="1.0")
    login = _entrar_coord(cliente, "codigo-coord")
    assert login.status_code == 302
    pagina = cliente.get(
        "/coordinacion?fecha_desde=2026-12-01&fecha_hasta=2026-12-31&lat_min=4&lat_max=5&lon_min=-75&lon_max=-74"
    )
    assert pagina.status_code == 200
    assert str(audio_id) in pagina.text
    assert str(foto_id) in pagina.text
    assert "pendiente" in pagina.text
    assert "2026-01-01" not in pagina.text
    vista = cliente.get(f"/coordinacion/audios/{audio_id}")
    assert vista.status_code == 200
    assert "<audio" in vista.text
    archivo = cliente.get(f"/coordinacion/audios/{audio_id}/archivo")
    assert archivo.status_code == 200
    assert archivo.headers["content-type"].startswith("audio/")
    zip_resp = cliente.get(
        "/coordinacion/josm.zip?fecha_desde=2026-12-01&fecha_hasta=2026-12-31&lat_min=4&lat_max=5&lon_min=-75&lon_max=-74"
    )
    assert zip_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
        nombres = zf.namelist()
        assert "audios.txt" in nombres
        assert "fotos.txt" in nombres
        assert not any(nombre.endswith((".ogg", ".m4a", ".mp4")) for nombre in nombres)
        texto = zf.read("audios.txt").decode()
        assert f"id={audio_id}" in texto
        assert "token" not in texto
    csrf = _csrf(cliente)
    procesado = cliente.post(
        f"/coordinacion/audios/{audio_id}/procesar",
        data={"csrf": csrf},
        follow_redirects=False,
    )
    assert procesado.status_code == 303
    aceptar_audio(cliente, token="token-usuario-dos")
    subir_audio(cliente, token="token-usuario-dos", tmp_path=tmp_path)
    baja = cliente.post(
        "/coordinacion/usuarios/procesar",
        data={"osm_id": "202", "confirmar": "si", "csrf": csrf},
        follow_redirects=False,
    )
    assert baja.status_code == 303
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    fila_usuario = conexion.execute("SELECT motivo_procesado FROM audios WHERE osm_id = 202").fetchone()
    assert fila_usuario["motivo_procesado"] == "solicitud_titular"
    acciones = [fila["accion"] for fila in conexion.execute("SELECT accion FROM auditoria").fetchall()]
    for esperada in ("listado", "ver_audio", "reproducir_audio", "marcar_procesado", "solicitud_titular"):
        assert esperada in acciones
    restantes = conexion.execute("SELECT ruta FROM audios").fetchall()
    conexion.close()
    rutas = {Path(fila["ruta"]).resolve() for fila in restantes if fila["ruta"]}
    en_disco = {ruta.resolve() for ruta in Path(cliente.entorno["config"].ruta_audios).glob("*")}
    assert en_disco == rutas


def test_coordinacion_lee_texto_en_solo_texto(entorno, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from receptor.main import crear_app

    config = entorno["config"].__class__(**{**entorno["config"].__dict__, "audio_modo": "solo_texto"})
    monkeypatch.setattr("receptor.audios.transcribir", lambda _ruta: "cruce sin rampa")
    app = crear_app(config)
    with TestClient(app) as cliente:
        aceptar_audio(cliente)
        audio_id = subir_audio(cliente, tmp_path=tmp_path).json()["id"]
        _entrar_coord(cliente, "codigo-coord")
        vista = cliente.get(f"/coordinacion/audios/{audio_id}")
        assert vista.status_code == 200
        assert "cruce sin rampa" in vista.text
        assert "<audio" not in vista.text
        archivo = cliente.get(f"/coordinacion/audios/{audio_id}/archivo")
        assert archivo.status_code == 404
        zip_resp = cliente.get("/coordinacion/josm.zip")
        with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
            texto = zf.read("audios.txt").decode()
            assert "cruce sin rampa" in texto
            assert not any(nombre.endswith((".ogg", ".m4a")) for nombre in zf.namelist())
