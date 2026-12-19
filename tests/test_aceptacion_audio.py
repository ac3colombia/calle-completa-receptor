"""Audio consent is a separate field. Old acceptance rows stay valid for photos."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from receptor.db import inicializar
from tests.conftest import aceptar, auth, subir


def test_migracion_autoriza_audio_no_rompe_filas(entorno):
    ruta = Path(entorno["config"].ruta_datos)
    ruta.mkdir(parents=True, exist_ok=True)
    sqlite = Path(entorno["config"].ruta_sqlite)
    conexion = sqlite3.connect(sqlite)
    conexion.execute(
        """
        CREATE TABLE aceptaciones (
            id INTEGER PRIMARY KEY,
            osm_id INTEGER NOT NULL,
            osm_usuario TEXT NOT NULL,
            fecha_utc TEXT NOT NULL,
            version_texto TEXT NOT NULL,
            version_app TEXT NOT NULL,
            revocada INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conexion.execute(
        """
        INSERT INTO aceptaciones (osm_id, osm_usuario, fecha_utc, version_texto, version_app, revocada)
        VALUES (101, 'usuario-uno', '2026-12-18T12:00:00Z', 'borrador-por-decidir', '1.0', 0)
        """
    )
    conexion.commit()
    conexion.close()

    conexion = inicializar(entorno["config"])
    fila = conexion.execute("SELECT * FROM aceptaciones WHERE osm_id = 101").fetchone()
    assert fila["version_texto"] == "borrador-por-decidir"
    assert int(fila["autoriza_audio"]) == 0
    conexion.close()


def test_aceptacion_sin_audio_sigue_valida_para_fotos(cliente):
    aceptar(cliente)
    mia = cliente.get("/v1/aceptaciones/mia", headers=auth()).json()["aceptacion"]
    assert mia["autoriza_audio"] is False
    assert subir(cliente).status_code == 200


def test_aceptacion_puede_anadir_autoriza_audio(cliente):
    aceptar(cliente)
    respuesta = cliente.post(
        "/v1/aceptaciones",
        headers=auth(),
        json={
            "version_texto": "borrador-por-decidir",
            "version_app": "1.0",
            "autoriza_audio": True,
        },
    )
    assert respuesta.status_code == 200
    assert respuesta.json()["autoriza_audio"] is True
    mia = cliente.get("/v1/aceptaciones/mia", headers=auth()).json()["aceptacion"]
    assert mia["autoriza_audio"] is True
