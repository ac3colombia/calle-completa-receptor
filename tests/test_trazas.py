"""GPX trace upload: acceptance, validation, caps, deletion, and retention."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from receptor.main import crear_app
from receptor.retencion import ejecutar
from tests.conftest import aceptar, auth, jpeg_minimo


GPX_MINIMO = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="prueba" xmlns="http://www.topografix.com/GPX/1/1">
  <metadata>
    <name>secreto-de-la-persona</name>
    <author><name>usuario-uno</name></author>
  </metadata>
  <trk>
    <name>mapa-privado</name>
    <trkseg>
      <trkpt lat="4.6500000" lon="-74.0600000">
        <ele>2600</ele>
        <time>2026-12-18T15:00:00Z</time>
      </trkpt>
      <trkpt lat="4.6510000" lon="-74.0610000">
        <time>2026-12-18T15:01:00Z</time>
      </trkpt>
    </trkseg>
  </trk>
</gpx>
"""


def gpx_bytes(texto: str = GPX_MINIMO) -> bytes:
    return texto.encode("utf-8")


def subir_traza(
    client: TestClient,
    token: str = "token-secreto-ejemplo",
    contenido: bytes | None = None,
    nombre: str = "traza.gpx",
    tipo: str = "application/gpx+xml",
    **extra,
):
    datos = {"autoriza_guardar": "true"}
    datos.update({k: str(v) for k, v in extra.items() if k != "archivo"})
    archivo = contenido if contenido is not None else gpx_bytes()
    return client.post(
        "/v1/trazas",
        headers=auth(token),
        data=datos,
        files={"archivo": (nombre, archivo, tipo)},
    )


def test_traza_sin_bearer_401(cliente):
    respuesta = cliente.post("/v1/trazas", data={"autoriza_guardar": "true"})
    assert respuesta.status_code == 401


def test_traza_sin_aceptacion_o_revocada(cliente):
    respuesta = subir_traza(cliente)
    assert respuesta.status_code == 403
    assert list(Path(cliente.entorno["config"].ruta_trazas).glob("*")) == []
    aceptar(cliente)
    assert cliente.delete("/v1/mis-datos", headers=auth()).status_code == 200
    respuesta = subir_traza(cliente)
    assert respuesta.status_code == 403
    assert list(Path(cliente.entorno["config"].ruta_trazas).glob("*")) == []


def test_traza_autoriza_guardar_falso_o_ausente(cliente):
    aceptar(cliente)
    sin_campo = cliente.post(
        "/v1/trazas",
        headers=auth(),
        files={"archivo": ("traza.gpx", gpx_bytes(), "application/gpx+xml")},
    )
    assert sin_campo.status_code == 400
    falso = subir_traza(cliente, autoriza_guardar="false")
    assert falso.status_code == 400
    assert "autorizar" in falso.json()["detail"].lower()


def test_traza_no_exige_autoriza_audio(cliente):
    aceptar(cliente)
    respuesta = subir_traza(cliente)
    assert respuesta.status_code == 200, respuesta.text
    assert "id" in respuesta.json()


def test_traza_demasiado_grande_413(cliente):
    aceptar(cliente)
    grande = gpx_bytes() + b" " * (2049 * 1024)
    respuesta = subir_traza(cliente, contenido=grande)
    assert respuesta.status_code == 413
    assert "tamaño" in respuesta.json()["detail"].lower()
    assert list(Path(cliente.entorno["config"].ruta_trazas).glob("*")) == []


def test_archivo_no_gpx_400(cliente):
    aceptar(cliente)
    jpeg = subir_traza(cliente, contenido=jpeg_minimo(), nombre="traza.gpx")
    assert jpeg.status_code == 400
    assert "GPX" in jpeg.json()["detail"]
    roto = subir_traza(cliente, contenido=b"<gpx version='1.1'><trk>")
    assert roto.status_code == 400
    vacio = subir_traza(
        cliente,
        contenido=b'<?xml version="1.0"?><gpx version="1.1" creator="x"></gpx>',
    )
    assert vacio.status_code == 400
    bomba = subir_traza(
        cliente,
        contenido=b'<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY x "y">]><gpx version="1.1"></gpx>',
    )
    assert bomba.status_code == 400
    assert list(Path(cliente.entorno["config"].ruta_cuarentena).glob("**/*")) == []
    assert list(Path(cliente.entorno["config"].ruta_trazas).glob("*")) == []


def test_traza_demasiados_puntos(entorno):
    config = entorno["config"].__class__(**{**entorno["config"].__dict__, "max_traza_puntos": 1})
    app = crear_app(config)
    with TestClient(app) as cliente:
        aceptar(cliente)
        respuesta = subir_traza(cliente)
        assert respuesta.status_code == 400
        assert "puntos" in respuesta.json()["detail"].lower()
        assert list(Path(config.ruta_trazas).glob("*")) == []


def test_subida_correcta_devuelve_id_y_limpia_cuarentena(cliente):
    aceptar(cliente)
    respuesta = subir_traza(cliente, fecha="2026-12-18")
    assert respuesta.status_code == 200, respuesta.text
    traza_id = respuesta.json()["id"]
    assert list(Path(cliente.entorno["config"].ruta_cuarentena).glob("**/*")) == []
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    fila = conexion.execute("SELECT * FROM trazas WHERE id = ?", (traza_id,)).fetchone()
    conexion.close()
    assert fila["osm_id"] == 101
    assert fila["osm_usuario"] == "usuario-uno"
    assert fila["puntos"] == 2
    assert fila["fecha"] == "2026-12-18"
    guardada = Path(fila["ruta"])
    assert guardada.is_file()
    texto = guardada.read_text(encoding="utf-8")
    assert "secreto-de-la-persona" not in texto
    assert "usuario-uno" not in texto
    assert "mapa-privado" not in texto
    assert 'lat="4.65"' in texto
    assert "<trkpt" in texto


def test_dueno_borra_traza_y_otro_recibe_404(cliente):
    aceptar(cliente)
    aceptar(cliente, token="token-usuario-dos")
    traza_id = subir_traza(cliente).json()["id"]
    ajeno = cliente.delete(f"/v1/trazas/{traza_id}", headers=auth("token-usuario-dos"))
    assert ajeno.status_code == 404
    propio = cliente.delete(f"/v1/trazas/{traza_id}", headers=auth())
    assert propio.status_code == 200
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    assert conexion.execute("SELECT COUNT(*) FROM trazas").fetchone()[0] == 0
    conexion.close()
    assert list(Path(cliente.entorno["config"].ruta_trazas).glob("*")) == []


def test_mis_datos_borra_trazas(cliente):
    aceptar(cliente)
    assert subir_traza(cliente).status_code == 200
    respuesta = cliente.delete("/v1/mis-datos", headers=auth())
    assert respuesta.status_code == 200
    assert respuesta.json()["trazas_borradas"] == 1
    assert list(Path(cliente.entorno["config"].ruta_trazas).glob("*")) == []
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    assert conexion.execute("SELECT COUNT(*) FROM trazas WHERE osm_id = 101").fetchone()[0] == 0
    conexion.close()


def test_tope_diario_trazas_por_usuario(entorno):
    config = entorno["config"].__class__(**{**entorno["config"].__dict__, "max_trazas_dia": 1})
    app = crear_app(config)
    with TestClient(app) as cliente:
        aceptar(cliente)
        aceptar(cliente, token="token-usuario-dos")
        assert subir_traza(cliente).status_code == 200
        segunda = subir_traza(cliente)
        assert segunda.status_code == 429
        assert subir_traza(cliente, token="token-usuario-dos").status_code == 200


def test_retencion_borra_trazas_viejas_y_deja_recientes(cliente):
    aceptar(cliente)
    traza_id = subir_traza(cliente).json()["id"]
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    fila = conexion.execute("SELECT ruta FROM trazas WHERE id = ?", (traza_id,)).fetchone()
    vieja = Path(cliente.entorno["config"].ruta_trazas) / "vieja.gpx"
    vieja.write_bytes(gpx_bytes())
    antigua = (datetime.now(timezone.utc) - timedelta(days=181)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    conexion.execute(
        """
        INSERT INTO trazas (
            osm_id, osm_usuario, ruta, puntos, lat_min, lat_max, lon_min, lon_max,
            fecha, version_gpx, guardado_en
        ) VALUES (101, 'usuario-uno', ?, 2, 4.6, 4.7, -74.1, -74.0, '2025-01-01', '1.1', ?)
        """,
        (str(vieja), antigua),
    )
    conexion.commit()
    conexion.close()
    resumen = ejecutar(cliente.entorno["config"])
    assert resumen["trazas_pendientes_borradas"] == 1
    assert not vieja.exists()
    assert Path(fila["ruta"]).exists()
