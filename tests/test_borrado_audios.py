"""Owners can delete voice notes. User deletion and retention also remove audios."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from receptor.retencion import ejecutar
from tests.conftest import aceptar_audio, auth
from tests.test_audios import subir_audio


def test_dueno_borra_audio_y_otro_recibe_404(cliente, tmp_path):
    aceptar_audio(cliente)
    aceptar_audio(cliente, token="token-usuario-dos")
    audio_id = subir_audio(cliente, tmp_path=tmp_path).json()["id"]
    ajeno = cliente.delete(f"/v1/audios/{audio_id}", headers=auth("token-usuario-dos"))
    assert ajeno.status_code == 404
    propio = cliente.delete(f"/v1/audios/{audio_id}", headers=auth())
    assert propio.status_code == 200
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    assert conexion.execute("SELECT COUNT(*) FROM audios").fetchone()[0] == 0
    conexion.close()
    assert list(Path(cliente.entorno["config"].ruta_audios).glob("*")) == []


def test_mis_datos_borra_audios(cliente, tmp_path):
    aceptar_audio(cliente)
    assert subir_audio(cliente, tmp_path=tmp_path).status_code == 200
    respuesta = cliente.delete("/v1/mis-datos", headers=auth())
    assert respuesta.status_code == 200
    assert respuesta.json()["audios_borrados"] == 1
    assert list(Path(cliente.entorno["config"].ruta_audios).glob("*")) == []
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    assert conexion.execute("SELECT COUNT(*) FROM audios WHERE osm_id = 101").fetchone()[0] == 0
    conexion.close()


def test_retencion_borra_audios_viejos_y_deja_recientes(cliente, tmp_path):
    aceptar_audio(cliente)
    audio_id = subir_audio(cliente, tmp_path=tmp_path).json()["id"]
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    fila = conexion.execute("SELECT ruta FROM audios WHERE id = ?", (audio_id,)).fetchone()
    viejo = Path(cliente.entorno["config"].ruta_audios) / "viejo.ogg"
    viejo.write_bytes(b"OggSviejo")
    antigua = (datetime.now(timezone.utc) - timedelta(days=120)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    conexion.execute(
        """
        INSERT INTO audios (
            osm_id, osm_usuario, ruta, texto, lat, lon, fecha,
            tipo_objeto, id_objeto, formato, duracion_segundos, guardado_en
        ) VALUES (101, 'usuario-uno', ?, NULL, 4.6, -74.0, '2025-01-01', NULL, NULL, 'ogg', 1.0, ?)
        """,
        (str(viejo), antigua),
    )
    conexion.commit()
    conexion.close()
    resumen = ejecutar(cliente.entorno["config"])
    assert resumen["audios_borrados_por_antiguedad"] == 1
    assert not viejo.exists()
    assert Path(fila["ruta"]).exists()
