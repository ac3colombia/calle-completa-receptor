from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import piexif
import pytest
from fastapi.testclient import TestClient

from receptor.difuminar import ErrorDifuminado, difuminar
from receptor.main import crear_app
from receptor.retencion import ejecutar
from tests.conftest import aceptar, auth, jpeg_minimo, subir

RAIZ = Path(__file__).resolve().parents[1]
EJEMPLOS = sorted((RAIZ / "ejemplos").glob("*.jpg"))


def test_salud_sin_autenticacion(cliente):
    respuesta = cliente.get("/salud")
    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["estado"] == "ok"
    assert "espacio_usado_bytes" in cuerpo
    texto = respuesta.text.lower()
    for prohibido in ("token", "usuario", "osm_usuario", "/datos", "sqlite"):
        assert prohibido not in texto


def test_v1_sin_bearer_401(cliente):
    assert cliente.get("/v1/aceptaciones/mia").status_code == 401
    assert cliente.post("/v1/aceptaciones", json={"version_texto": "x", "version_app": "y"}).status_code == 401
    assert cliente.delete("/v1/mis-datos").status_code == 401


def test_token_rechazado_por_osm_401(cliente):
    respuesta = cliente.get("/v1/aceptaciones/mia", headers=auth("token-rechazado"))
    assert respuesta.status_code == 401


def test_identidad_cache_y_sin_token_en_sqlite_ni_log(cliente, caplog):
    caplog.set_level("INFO")
    aceptar(cliente)
    primera = cliente.entorno["estado"].llamadas_identidad
    respuesta = cliente.get("/v1/aceptaciones/mia", headers=auth())
    assert respuesta.status_code == 200
    assert respuesta.json()["aceptacion"]["osm_id"] == 101
    assert respuesta.json()["aceptacion"]["osm_usuario"] == "usuario-uno"
    assert cliente.entorno["estado"].llamadas_identidad == primera
    db = Path(cliente.entorno["config"].ruta_sqlite).read_bytes()
    assert b"token-secreto-ejemplo" not in db
    assert "token-secreto-ejemplo" not in caplog.text
    assert "usuario-uno" not in caplog.text


def test_user_agent_hacia_osm(cliente):
    cliente.get("/v1/aceptaciones/mia", headers=auth())
    assert cliente.entorno["estado"].user_agents
    assert cliente.entorno["estado"].user_agents[-1] == "CalleCompletaReceptor/0.1.0"


def test_aceptaciones_varias_versiones_y_mia(cliente):
    aceptar(cliente, version_app="1.0")
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    # A second text version is stored as another row for the same user.
    conexion.execute(
        """
        INSERT INTO aceptaciones (osm_id, osm_usuario, fecha_utc, version_texto, version_app, revocada)
        VALUES (101, 'usuario-uno', '2026-12-18T12:00:00Z', 'texto-anterior', '0.9', 0)
        """
    )
    conexion.commit()
    filas = conexion.execute("SELECT version_texto, version_app, osm_usuario FROM aceptaciones WHERE osm_id = 101").fetchall()
    assert len(filas) == 2
    mia = cliente.get("/v1/aceptaciones/mia", headers=auth()).json()["aceptacion"]
    assert mia["version_texto"] == "borrador-por-decidir"
    assert mia["version_app"] == "1.0"
    assert mia["fecha_utc"].endswith("Z")
    conexion.close()


def test_rechazo_version_texto_no_vigente(cliente):
    respuesta = cliente.post(
        "/v1/aceptaciones",
        headers=auth(),
        json={"version_texto": "otra", "version_app": "1.0"},
    )
    assert respuesta.status_code == 400


def test_foto_sin_aceptacion_o_revocada(cliente):
    respuesta = subir(cliente)
    assert respuesta.status_code == 403
    fotos = Path(cliente.entorno["config"].ruta_fotos)
    assert list(fotos.glob("*")) == []
    aceptar(cliente)
    assert cliente.delete("/v1/mis-datos", headers=auth()).status_code == 200
    respuesta = subir(cliente)
    assert respuesta.status_code == 403
    assert list(fotos.glob("*")) == []


def test_autoriza_guardar_falso_o_ausente(cliente):
    aceptar(cliente)
    datos_base = {
        "lat": "4.65",
        "lon": "-74.06",
        "fecha": "2026-12-18",
        "tipo_pregunta": "superficie",
        "tipo_objeto": "way",
        "id_objeto": "123",
        "respuesta": "pavimento",
    }
    sin_campo = cliente.post(
        "/v1/fotos",
        headers=auth(),
        data=datos_base,
        files={"archivo": ("foto.jpg", jpeg_minimo(), "image/jpeg")},
    )
    assert sin_campo.status_code == 400
    falso = cliente.post(
        "/v1/fotos",
        headers=auth(),
        data={**datos_base, "autoriza_guardar": "false"},
        files={"archivo": ("foto.jpg", jpeg_minimo(), "image/jpeg")},
    )
    assert falso.status_code == 400


def test_jpeg_demasiado_grande(cliente):
    aceptar(cliente)
    grande = jpeg_minimo() + b"\x00" * (601 * 1024)
    respuesta = subir(cliente, contenido=grande)
    assert respuesta.status_code == 413


def test_archivo_no_jpeg(cliente):
    aceptar(cliente)
    respuesta = subir(cliente, contenido=b"no-es-jpeg")
    assert respuesta.status_code == 400


def test_subida_correcta_borra_original_y_gps(cliente):
    aceptar(cliente)
    respuesta = subir(cliente, contenido=jpeg_minimo(con_gps=True))
    assert respuesta.status_code == 200, respuesta.text
    foto_id = respuesta.json()["id"]
    cuarentena = Path(cliente.entorno["config"].ruta_cuarentena)
    assert list(cuarentena.glob("**/*")) == []
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    fila = conexion.execute("SELECT * FROM fotos WHERE id = ?", (foto_id,)).fetchone()
    assert fila["lat"] == 4.65
    assert fila["lon"] == -74.06
    assert fila["fecha"] == "2026-12-18"
    guardada = Path(fila["ruta"])
    assert guardada.is_file()
    exif = piexif.load(str(guardada))
    assert exif.get("GPS") in ({}, None) or not exif["GPS"]
    conexion.close()


def test_difuminar_falla_no_deja_rastro(cliente, monkeypatch):
    aceptar(cliente)

    def falla(*_args, **_kwargs):
        raise ErrorDifuminado("fallo de prueba")

    monkeypatch.setattr("receptor.fotos.difuminar", falla)
    respuesta = subir(cliente)
    assert respuesta.status_code == 500
    assert list(Path(cliente.entorno["config"].ruta_cuarentena).glob("**/*")) == []
    assert list(Path(cliente.entorno["config"].ruta_fotos).glob("*")) == []
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    assert conexion.execute("SELECT COUNT(*) FROM fotos").fetchone()[0] == 0
    conexion.close()


def test_dueno_borra_y_otro_recibe_404(cliente):
    aceptar(cliente)
    aceptar(cliente, token="token-usuario-dos")
    foto_id = subir(cliente).json()["id"]
    ajeno = cliente.delete(f"/v1/fotos/{foto_id}", headers=auth("token-usuario-dos"))
    assert ajeno.status_code == 404
    propio = cliente.delete(f"/v1/fotos/{foto_id}", headers=auth())
    assert propio.status_code == 200
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    assert conexion.execute("SELECT COUNT(*) FROM fotos").fetchone()[0] == 0
    conexion.close()


def test_borrar_mis_datos_revoca_y_conserva_filas(cliente):
    aceptar(cliente)
    subir(cliente)
    respuesta = cliente.delete("/v1/mis-datos", headers=auth())
    assert respuesta.status_code == 200
    assert list(Path(cliente.entorno["config"].ruta_fotos).glob("*")) == []
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    assert conexion.execute("SELECT COUNT(*) FROM fotos WHERE osm_id = 101").fetchone()[0] == 0
    filas = conexion.execute("SELECT revocada FROM aceptaciones WHERE osm_id = 101").fetchall()
    assert filas
    assert all(fila["revocada"] == 1 for fila in filas)
    conexion.close()


def test_tope_diario_por_usuario(entorno):
    config = entorno["config"]
    config = config.__class__(**{**config.__dict__, "max_fotos_dia": 1})
    app = crear_app(config)
    with TestClient(app) as cliente:
        aceptar(cliente)
        aceptar(cliente, token="token-usuario-dos")
        assert subir(cliente).status_code == 200
        segunda = subir(cliente)
        assert segunda.status_code == 429
        conexion = sqlite3.connect(config.ruta_sqlite)
        assert conexion.execute("SELECT COUNT(*) FROM fotos WHERE osm_id = 101").fetchone()[0] == 1
        conexion.close()
        assert subir(cliente, token="token-usuario-dos").status_code == 200


def test_tope_disco_no_borra_antiguo(entorno):
    config = entorno["config"]
    app = crear_app(config)
    with TestClient(app) as cliente:
        aceptar(cliente)
        assert subir(cliente).status_code == 200
        fotos_antes = list(Path(config.ruta_fotos).glob("*"))
        assert fotos_antes
    usado = Path(config.ruta_sqlite).stat().st_size + sum(p.stat().st_size for p in fotos_antes)
    # Leave the stored photo in place and set the cap just below current usage plus a new upload.
    ajustada = config.__class__(**{**config.__dict__, "max_gb": (usado + 100) / (1024 ** 3)})
    app2 = crear_app(ajustada)
    with TestClient(app2) as cliente:
        respuesta = subir(cliente)
        assert respuesta.status_code == 507
        assert "no se borró" in respuesta.json()["detail"].lower() or "No se borró" in respuesta.json()["detail"]
    assert all(p.exists() for p in fotos_antes)


def test_lista_permitida_bloquea(entorno):
    config = entorno["config"].__class__(**{**entorno["config"].__dict__, "usuarios_permitidos": frozenset({101})})
    app = crear_app(config)
    with TestClient(app) as cliente:
        respuesta = cliente.get("/v1/aceptaciones/mia", headers=auth("token-usuario-dos"))
        assert respuesta.status_code == 403


def test_limite_ip_429(entorno):
    config = entorno["config"].__class__(**{**entorno["config"].__dict__, "limite_ip_por_minuto": 2})
    app = crear_app(config)
    with TestClient(app) as cliente:
        assert cliente.get("/v1/aceptaciones/mia", headers=auth()).status_code == 200
        assert cliente.get("/v1/aceptaciones/mia", headers=auth()).status_code == 200
        assert cliente.get("/v1/aceptaciones/mia", headers=auth()).status_code == 429


def test_retencion_borra_viejas_y_deja_recientes(cliente):
    aceptar(cliente)
    foto_id = subir(cliente).json()["id"]
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    fila = conexion.execute("SELECT ruta FROM fotos WHERE id = ?", (foto_id,)).fetchone()
    vieja = Path(cliente.entorno["config"].ruta_fotos) / "vieja.jpg"
    vieja.write_bytes(jpeg_minimo())
    antigua = (datetime.now(timezone.utc) - timedelta(days=181)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    conexion.execute(
        """
        INSERT INTO fotos (
            osm_id, osm_usuario, ruta, lat, lon, direccion_camara, fecha,
            tipo_pregunta, tipo_objeto, id_objeto, respuesta, regiones_difuminadas, guardado_en
        ) VALUES (101, 'usuario-uno', ?, 4.6, -74.0, NULL, '2025-01-01', 'x', 'way', '1', 'y', 0, ?)
        """,
        (str(vieja), antigua),
    )
    conexion.commit()
    conexion.close()
    resumen = ejecutar(cliente.entorno["config"])
    assert resumen["fotos_pendientes_borradas"] == 1
    assert not vieja.exists()
    assert Path(fila["ruta"]).exists()


def test_retencion_cuarentena_huerfana(cliente):
    raiz = Path(cliente.entorno["config"].ruta_cuarentena)
    vieja = raiz / "vieja"
    reciente = raiz / "reciente"
    vieja.mkdir()
    reciente.mkdir()
    (vieja / "original.jpg").write_bytes(b"x")
    (reciente / "original.jpg").write_bytes(b"y")
    pasado = time.time() - 7200
    os.utime(vieja, (pasado, pasado))
    resumen = ejecutar(cliente.entorno["config"])
    assert resumen["huerfanos_borrados"] >= 1
    assert not vieja.exists()
    assert reciente.exists()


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


def test_no_coordinador_no_entra(cliente):
    respuesta = _entrar_coord(cliente, "codigo-ajeno")
    assert respuesta.status_code == 403


def test_filtro_borrado_zip_y_auditoria(cliente):
    aceptar(cliente)
    foto_id = subir(cliente, fecha="2026-12-18").json()["id"]
    subir(cliente, fecha="2026-01-01", lat="1.0", lon="1.0")
    login = _entrar_coord(cliente, "codigo-coord")
    assert login.status_code == 302
    pagina = cliente.get("/coordinacion?fecha_desde=2026-12-01&fecha_hasta=2026-12-31&lat_min=4&lat_max=5&lon_min=-75&lon_max=-74")
    assert pagina.status_code == 200
    assert "Id OSM: 303" in pagina.text
    assert f">{foto_id}<" in pagina.text or f"Foto {foto_id}" in pagina.text
    assert "2026-01-01" not in pagina.text
    vista = cliente.get(f"/coordinacion/fotos/{foto_id}")
    assert vista.status_code == 200
    zip_resp = cliente.get("/coordinacion/josm.zip?fecha_desde=2026-12-01&fecha_hasta=2026-12-31&lat_min=4&lat_max=5&lon_min=-75&lon_max=-74")
    assert zip_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
        nombres = zf.namelist()
        assert "fotos.txt" in nombres
        jpeg_nombre = f"foto-{foto_id}.jpg"
        assert jpeg_nombre in nombres
        texto = zf.read("fotos.txt").decode()
        assert f"id={foto_id}" in texto
        assert "token" not in texto
        exif = piexif.load(zf.read(jpeg_nombre))
        assert exif["GPS"]
        assert piexif.GPSIFD.GPSLatitude in exif["GPS"]
        assert piexif.GPSIFD.GPSImgDirection in exif["GPS"]
    csrf = _csrf(cliente)
    respuesta_blur = cliente.post(
        f"/coordinacion/fotos/{foto_id}/difuminado",
        data={"csrf": csrf, "difuminado_ok": "si"},
        follow_redirects=False,
    )
    assert respuesta_blur.status_code == 303
    procesado = cliente.post(
        f"/coordinacion/fotos/{foto_id}/procesar",
        data={"csrf": csrf},
        follow_redirects=False,
    )
    assert procesado.status_code == 303
    aceptar(cliente, token="token-usuario-dos")
    subir(cliente, token="token-usuario-dos")
    baja = cliente.post(
        "/coordinacion/usuarios/procesar",
        data={"osm_id": "202", "confirmar": "si", "csrf": csrf},
        follow_redirects=False,
    )
    assert baja.status_code == 303
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    fila_usuario = conexion.execute("SELECT motivo_procesado FROM fotos WHERE osm_id = 202").fetchone()
    assert fila_usuario["motivo_procesado"] == "solicitud_titular"
    rev = conexion.execute("SELECT revocada FROM aceptaciones WHERE osm_id = 202").fetchall()
    assert rev and all(fila["revocada"] == 1 for fila in rev)
    acciones = [fila["accion"] for fila in conexion.execute("SELECT accion FROM auditoria").fetchall()]
    for esperada in ("login_correcto", "listado", "ver_foto", "exportar_josm", "marcar_procesado", "solicitud_titular"):
        assert esperada in acciones
    conexion.close()


def test_logs_sin_token_usuario_ni_clave(cliente, caplog):
    caplog.set_level("DEBUG")
    aceptar(cliente)
    subir(cliente)
    _entrar_coord(cliente, "codigo-coord")
    texto = caplog.text
    assert "token-secreto-ejemplo" not in texto
    assert "usuario-uno" not in texto
    assert "AGE-SECRET-KEY-PRUEBA-NO-REAL" not in texto
    assert "secreto-oauth-prueba" not in texto


@pytest.mark.parametrize("ruta", EJEMPLOS)
def test_difuminar_detecta_region_en_ejemplos(ruta, tmp_path):
    salida = tmp_path / "salida.jpg"
    informe = difuminar(str(ruta), str(salida))
    assert informe["total"] >= 1
    assert salida.is_file()
    assert informe["total"] == informe["caras"] + informe["placas"]
