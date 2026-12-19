"""Existing photo and audio rows stay pending after the processed-state migration."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from receptor.db import inicializar
from tests.conftest import jpeg_minimo


def test_migracion_deja_filas_anteriores_pendientes(entorno):
    ruta = Path(entorno["config"].ruta_datos)
    ruta.mkdir(parents=True, exist_ok=True)
    (ruta / "fotos").mkdir(exist_ok=True)
    foto = ruta / "fotos" / "vieja.jpg"
    foto.write_bytes(jpeg_minimo())
    sqlite = Path(entorno["config"].ruta_sqlite)
    conexion = sqlite3.connect(sqlite)
    conexion.execute(
        """
        CREATE TABLE fotos (
            id INTEGER PRIMARY KEY,
            osm_id INTEGER NOT NULL,
            osm_usuario TEXT NOT NULL,
            ruta TEXT NOT NULL,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            direccion_camara REAL,
            fecha TEXT NOT NULL,
            tipo_pregunta TEXT NOT NULL,
            tipo_objeto TEXT NOT NULL,
            id_objeto TEXT NOT NULL,
            respuesta TEXT NOT NULL,
            regiones_difuminadas INTEGER NOT NULL,
            guardado_en TEXT NOT NULL
        )
        """
    )
    conexion.execute(
        """
        CREATE TABLE audios (
            id INTEGER PRIMARY KEY,
            osm_id INTEGER NOT NULL,
            osm_usuario TEXT NOT NULL,
            ruta TEXT,
            texto TEXT,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            fecha TEXT NOT NULL,
            tipo_objeto TEXT,
            id_objeto TEXT,
            formato TEXT NOT NULL,
            duracion_segundos REAL NOT NULL,
            guardado_en TEXT NOT NULL
        )
        """
    )
    conexion.execute(
        """
        INSERT INTO fotos (
            osm_id, osm_usuario, ruta, lat, lon, direccion_camara, fecha,
            tipo_pregunta, tipo_objeto, id_objeto, respuesta, regiones_difuminadas, guardado_en
        ) VALUES (101, 'usuario-uno', ?, 4.6, -74.0, NULL, '2026-12-01', 'x', 'way', '1', 'y', 0, '2026-12-01T00:00:00Z')
        """,
        (str(foto),),
    )
    conexion.execute(
        """
        INSERT INTO audios (
            osm_id, osm_usuario, ruta, texto, lat, lon, fecha,
            tipo_objeto, id_objeto, formato, duracion_segundos, guardado_en
        ) VALUES (101, 'usuario-uno', NULL, 'nota', 4.6, -74.0, '2026-12-01', NULL, NULL, 'ogg', 1.0, '2026-12-01T00:00:00Z')
        """
    )
    conexion.commit()
    conexion.close()

    conexion = inicializar(entorno["config"])
    foto_fila = conexion.execute("SELECT * FROM fotos WHERE osm_id = 101").fetchone()
    audio_fila = conexion.execute("SELECT * FROM audios WHERE osm_id = 101").fetchone()
    assert foto_fila["procesado_en"] is None
    assert foto_fila["procesado_por"] is None
    assert foto_fila["motivo_procesado"] is None
    assert foto_fila["difuminado_ok"] is None
    assert foto_fila["publicada_en"] is None
    assert audio_fila["procesado_en"] is None
    assert audio_fila["motivo_procesado"] is None
    conexion.close()
