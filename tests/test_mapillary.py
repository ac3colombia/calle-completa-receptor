"""Reviewed-photo batch upload to Mapillary, with a fake uploader."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import piexif
from fastapi.testclient import TestClient

from receptor.main import crear_app
from receptor.mapillary import domingo_despues, ejecutar, jpeg_para_mapillary
from tests.conftest import aceptar, subir
from tests.fake_mapillary import SubidorFalso

TOKEN_PRUEBA = "token-mapillary-prueba"


def _config_mapillary(entorno, **cambios):
    base = {
        **entorno["config"].__dict__,
        "mapillary_usuario": "ac3colombia",
        "mapillary_token": TOKEN_PRUEBA,
        "mapillary_organizacion": "",
    }
    base.update(cambios)
    return entorno["config"].__class__(**base)


def _cliente_mapillary(entorno, fake: SubidorFalso | None = None, **cambios):
    app = crear_app(_config_mapillary(entorno, **cambios))
    app.state.subidor_mapillary = fake if fake is not None else SubidorFalso()
    cliente = TestClient(app)
    cliente.entorno = entorno
    cliente.fake = app.state.subidor_mapillary
    return cliente


def _entrar_coord(cliente, codigo: str = "codigo-coord"):
    inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    return cliente.get(f"/coordinacion/retorno?code={codigo}&state={estado}", follow_redirects=False)


def _csrf(cliente) -> str:
    pagina = cliente.get("/coordinacion")
    import re

    hallado = re.search(r'name="csrf" value="([^"]+)"', pagina.text)
    assert hallado, pagina.text
    return hallado.group(1)


def _fila(cliente, sql: str, args=()):
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    fila = conexion.execute(sql, args).fetchone()
    conexion.close()
    return fila


def _revisar(cliente, foto_id: int) -> None:
    csrf = _csrf(cliente)
    blur = cliente.post(
        f"/coordinacion/fotos/{foto_id}/difuminado",
        data={"csrf": csrf, "difuminado_ok": "si"},
        follow_redirects=False,
    )
    assert blur.status_code == 303
    procesado = cliente.post(
        f"/coordinacion/fotos/{foto_id}/procesar",
        data={"csrf": csrf},
        follow_redirects=False,
    )
    assert procesado.status_code == 303


def test_config_mapillary_vacia_por_defecto(monkeypatch, tmp_path):
    from receptor.config import cargar_config

    monkeypatch.setenv("VERSION", "0.1.0")
    monkeypatch.setenv("RUTA_DATOS", str(tmp_path / "datos"))
    monkeypatch.setenv("MODELOS_DIR", str(tmp_path / "modelos"))
    monkeypatch.setenv("USUARIOS_PERMITIDOS", "101")
    monkeypatch.delenv("MAPILLARY_USUARIO", raising=False)
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    monkeypatch.delenv("MAPILLARY_ORGANIZACION", raising=False)
    config = cargar_config()
    assert config.mapillary_usuario == ""
    assert config.mapillary_token == ""
    assert config.mapillary_organizacion == ""
    assert config.mapillary_activa is False


def test_domingo_despues_de_la_revision():
    # Wednesday 16 Dec 2026 in Bogota -> Sunday 20 Dec 2026.
    assert domingo_despues("2026-12-16T15:00:00Z").isoformat() == "2026-12-20"
    # Sunday review waits until the following Sunday.
    assert domingo_despues("2026-12-20T15:00:00Z").isoformat() == "2026-12-27"


def test_pagina_muestra_subida_apagada(cliente):
    aceptar(cliente)
    _entrar_coord(cliente)
    pagina = cliente.get("/coordinacion")
    assert pagina.status_code == 200
    assert 'href="/marca.css"' in pagina.text
    assert "AC3_logo-horizontal_color.svg" in pagina.text
    assert "La subida a Mapillary está apagada" in pagina.text
    assert "Subir lote revisado a Mapillary" not in pagina.text


def test_foto_pendiente_no_se_sube(entorno):
    fake = SubidorFalso()
    with _cliente_mapillary(entorno, fake) as cliente:
        aceptar(cliente)
        foto_id = subir(cliente).json()["id"]
        _entrar_coord(cliente)
        csrf = _csrf(cliente)
        respuesta = cliente.post(
            "/coordinacion/mapillary",
            data={"csrf": csrf},
            follow_redirects=False,
        )
        assert respuesta.status_code == 303
        assert fake.zips == []
        fila = _fila(cliente, "SELECT publicada_en FROM fotos WHERE id = ?", (foto_id,))
        assert fila["publicada_en"] is None


def test_boton_sube_lote_revisado_y_deja_exif_solo_en_la_copia(entorno):
    fake = SubidorFalso()
    with _cliente_mapillary(entorno, fake) as cliente:
        aceptar(cliente)
        foto_a = subir(cliente, fecha="2026-12-18T15:00:00Z").json()["id"]
        foto_b = subir(cliente, fecha="2026-12-18T15:00:20Z", lat="4.6501", lon="-74.0601").json()["id"]
        _entrar_coord(cliente)
        _revisar(cliente, foto_a)
        _revisar(cliente, foto_b)
        pagina = cliente.get("/coordinacion")
        assert "Subir lote revisado a Mapillary" in pagina.text
        csrf = _csrf(cliente)
        sin_csrf = cliente.post("/coordinacion/mapillary", data={}, follow_redirects=False)
        assert sin_csrf.status_code == 403
        respuesta = cliente.post(
            "/coordinacion/mapillary",
            data={"csrf": csrf},
            follow_redirects=False,
        )
        assert respuesta.status_code == 303
        assert len(fake.zips) == 1
        with zipfile.ZipFile(io.BytesIO(fake.zips[0])) as zf:
            nombres = zf.namelist()
            assert len(nombres) == 2
            exif = piexif.load(zf.read(nombres[0]))
            assert exif["GPS"]
            assert piexif.GPSIFD.GPSLatitude in exif["GPS"]
            assert piexif.ExifIFD.DateTimeOriginal in exif["Exif"]
        for foto_id in (foto_a, foto_b):
            fila = _fila(cliente, "SELECT ruta, publicada_en FROM fotos WHERE id = ?", (foto_id,))
            assert fila["publicada_en"]
            guardada = piexif.load(fila["ruta"])
            assert guardada.get("GPS") in ({}, None) or not guardada["GPS"]
        vista = cliente.get(f"/coordinacion/fotos/{foto_a}")
        assert 'href="/marca.css"' in vista.text
        assert "Publicada en Mapillary" in vista.text
        conexion = sqlite3.connect(entorno["config"].ruta_sqlite)
        conexion.row_factory = sqlite3.Row
        acciones = [fila["accion"] for fila in conexion.execute("SELECT accion FROM auditoria")]
        conexion.close()
        assert "subir_mapillary" in acciones


def test_fallo_deja_sin_publicar_y_el_reintento_funciona(entorno):
    fake = SubidorFalso(fallar=True)
    with _cliente_mapillary(entorno, fake) as cliente:
        aceptar(cliente)
        foto_id = subir(cliente).json()["id"]
        _entrar_coord(cliente)
        _revisar(cliente, foto_id)
        csrf = _csrf(cliente)
        cliente.post("/coordinacion/mapillary", data={"csrf": csrf}, follow_redirects=False)
        fila = _fila(cliente, "SELECT publicada_en FROM fotos WHERE id = ?", (foto_id,))
        assert fila["publicada_en"] is None
        fake.fallar = False
        cliente.post("/coordinacion/mapillary", data={"csrf": csrf}, follow_redirects=False)
        fila = _fila(cliente, "SELECT publicada_en FROM fotos WHERE id = ?", (foto_id,))
        assert fila["publicada_en"]
        assert len(fake.zips) == 1


def test_horario_del_domingo_y_boton_adelanta(entorno):
    fake = SubidorFalso()
    config = _config_mapillary(entorno)
    with _cliente_mapillary(entorno, fake) as cliente:
        aceptar(cliente)
        foto_id = subir(cliente).json()["id"]
        _entrar_coord(cliente)
        _revisar(cliente, foto_id)
        conexion = sqlite3.connect(config.ruta_sqlite)
        conexion.execute(
            "UPDATE fotos SET procesado_en = ? WHERE id = ?",
            ("2026-12-16T15:00:00Z", foto_id),
        )
        conexion.commit()
        conexion.close()
        jueves = datetime(2026, 12, 17, 15, 0, tzinfo=timezone.utc)
        domingo = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)
        resumen_jueves = ejecutar(config, ahora=jueves, subidor=fake)
        assert resumen_jueves["subidas"] == 0
        fila = _fila(cliente, "SELECT publicada_en FROM fotos WHERE id = ?", (foto_id,))
        assert fila["publicada_en"] is None
        csrf = _csrf(cliente)
        cliente.post("/coordinacion/mapillary", data={"csrf": csrf}, follow_redirects=False)
        fila = _fila(cliente, "SELECT publicada_en FROM fotos WHERE id = ?", (foto_id,))
        assert fila["publicada_en"]
        assert len(fake.zips) == 1

    fake_domingo = SubidorFalso()
    with _cliente_mapillary(entorno, fake_domingo) as cliente:
        aceptar(cliente)
        otra = subir(cliente, fecha="2026-12-18T16:00:00Z").json()["id"]
        _entrar_coord(cliente)
        _revisar(cliente, otra)
        conexion = sqlite3.connect(config.ruta_sqlite)
        conexion.execute(
            "UPDATE fotos SET procesado_en = ? WHERE id = ?",
            ("2026-12-16T18:00:00Z", otra),
        )
        conexion.commit()
        conexion.close()
        resumen_domingo = ejecutar(config, ahora=domingo, subidor=fake_domingo)
        assert resumen_domingo["subidas"] == 1
        fila = _fila(cliente, "SELECT publicada_en FROM fotos WHERE id = ?", (otra,))
        assert fila["publicada_en"]


def test_apagada_no_sube_aunque_haya_lote(entorno):
    fake = SubidorFalso()
    with TestClient(crear_app(entorno["config"])) as cliente:
        cliente.entorno = entorno
        aceptar(cliente)
        foto_id = subir(cliente).json()["id"]
        _entrar_coord(cliente)
        _revisar(cliente, foto_id)
        csrf = _csrf(cliente)
        respuesta = cliente.post(
            "/coordinacion/mapillary",
            data={"csrf": csrf},
            follow_redirects=False,
        )
        assert respuesta.status_code == 503
        resumen = ejecutar(entorno["config"], subidor=fake)
        assert resumen["apagada"] is True
        fila = _fila(cliente, "SELECT publicada_en FROM fotos WHERE id = ?", (foto_id,))
        assert fila["publicada_en"] is None
        assert fake.zips == []


def test_copia_no_cambia_el_jpeg_guardado(cliente):
    aceptar(cliente)
    foto_id = subir(cliente).json()["id"]
    fila = _fila(cliente, "SELECT * FROM fotos WHERE id = ?", (foto_id,))
    antes = open(fila["ruta"], "rb").read()
    copia = jpeg_para_mapillary(fila)
    despues = open(fila["ruta"], "rb").read()
    assert antes == despues
    assert piexif.load(copia)["GPS"]
    guardada = piexif.load(fila["ruta"])
    assert guardada.get("GPS") in ({}, None) or not guardada["GPS"]


def test_logs_sin_token_de_mapillary(entorno, caplog):
    fake = SubidorFalso()
    caplog.set_level("DEBUG")
    with _cliente_mapillary(entorno, fake) as cliente:
        aceptar(cliente)
        foto_id = subir(cliente).json()["id"]
        _entrar_coord(cliente)
        _revisar(cliente, foto_id)
        csrf = _csrf(cliente)
        cliente.post("/coordinacion/mapillary", data={"csrf": csrf}, follow_redirects=False)
    assert TOKEN_PRUEBA not in caplog.text
