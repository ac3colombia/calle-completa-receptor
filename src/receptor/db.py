"""SQLite storage on the data volume."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from typing import Iterator

from receptor.config import Config

ESQUEMA = """
CREATE TABLE IF NOT EXISTS aceptaciones (
    id INTEGER PRIMARY KEY,
    osm_id INTEGER NOT NULL,
    osm_usuario TEXT NOT NULL,
    fecha_utc TEXT NOT NULL,
    version_texto TEXT NOT NULL,
    version_app TEXT NOT NULL,
    revocada INTEGER NOT NULL DEFAULT 0,
    autoriza_audio INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fotos (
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
    guardado_en TEXT NOT NULL,
    procesado_en TEXT,
    procesado_por INTEGER,
    motivo_procesado TEXT,
    difuminado_ok INTEGER,
    publicada_en TEXT
);

CREATE TABLE IF NOT EXISTS auditoria (
    id INTEGER PRIMARY KEY,
    fecha_utc TEXT NOT NULL,
    coordinador_osm_id INTEGER,
    accion TEXT NOT NULL,
    objetivo TEXT,
    detalle TEXT
);

CREATE TABLE IF NOT EXISTS audios (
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
    guardado_en TEXT NOT NULL,
    procesado_en TEXT,
    procesado_por INTEGER,
    motivo_procesado TEXT
);

CREATE TABLE IF NOT EXISTS trazas (
    id INTEGER PRIMARY KEY,
    osm_id INTEGER NOT NULL,
    osm_usuario TEXT NOT NULL,
    ruta TEXT NOT NULL,
    puntos INTEGER NOT NULL,
    lat_min REAL NOT NULL,
    lat_max REAL NOT NULL,
    lon_min REAL NOT NULL,
    lon_max REAL NOT NULL,
    fecha TEXT NOT NULL,
    version_gpx TEXT NOT NULL,
    guardado_en TEXT NOT NULL,
    procesado_en TEXT,
    procesado_por INTEGER,
    motivo_procesado TEXT
);

CREATE INDEX IF NOT EXISTS idx_aceptaciones_usuario ON aceptaciones (osm_id, fecha_utc);
CREATE INDEX IF NOT EXISTS idx_fotos_usuario ON fotos (osm_id, guardado_en);
CREATE INDEX IF NOT EXISTS idx_fotos_guardado ON fotos (guardado_en);
CREATE INDEX IF NOT EXISTS idx_audios_usuario ON audios (osm_id, guardado_en);
CREATE INDEX IF NOT EXISTS idx_audios_guardado ON audios (guardado_en);
CREATE INDEX IF NOT EXISTS idx_trazas_usuario ON trazas (osm_id, guardado_en);
CREATE INDEX IF NOT EXISTS idx_trazas_guardado ON trazas (guardado_en);

CREATE TABLE IF NOT EXISTS emergencias (
    id INTEGER PRIMARY KEY,
    clave TEXT NOT NULL UNIQUE,
    nombre TEXT NOT NULL,
    abierta_en TEXT NOT NULL,
    abierta_por INTEGER NOT NULL,
    cerrada_en TEXT,
    cerrada_por INTEGER
);

CREATE TABLE IF NOT EXISTS temporales (
    id INTEGER PRIMARY KEY,
    id_publico TEXT NOT NULL UNIQUE,
    emergencia_id INTEGER NOT NULL,
    osm_id INTEGER NOT NULL,
    tipo TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    fecha_observacion TEXT NOT NULL,
    nota TEXT,
    foto_ruta TEXT,
    regiones_difuminadas INTEGER,
    difuminado_ok INTEGER,
    estado TEXT NOT NULL,
    verificado_en TEXT,
    verificado_por INTEGER,
    caduca_en TEXT,
    guardado_en TEXT NOT NULL,
    FOREIGN KEY (emergencia_id) REFERENCES emergencias(id)
);

CREATE INDEX IF NOT EXISTS idx_temporales_emergencia ON temporales (emergencia_id, estado);
CREATE INDEX IF NOT EXISTS idx_temporales_usuario ON temporales (osm_id, guardado_en);
CREATE INDEX IF NOT EXISTS idx_temporales_publico ON temporales (id_publico);
CREATE INDEX IF NOT EXISTS idx_emergencias_abierta ON emergencias (cerrada_en);

CREATE TABLE IF NOT EXISTS resumen_changesets (
    fecha_desde TEXT NOT NULL,
    fecha_hasta TEXT NOT NULL,
    actualizado_en TEXT NOT NULL,
    resumen_json TEXT NOT NULL,
    error TEXT,
    PRIMARY KEY (fecha_desde, fecha_hasta)
);

CREATE TABLE IF NOT EXISTS estadisticas_usuario (
    osm_id INTEGER PRIMARY KEY,
    actualizado_en TEXT NOT NULL,
    resumen_json TEXT NOT NULL,
    error TEXT
);
"""


def preparar_directorios(config: Config) -> None:
    os.makedirs(config.ruta_datos, exist_ok=True)
    os.makedirs(config.ruta_cuarentena, exist_ok=True)
    os.makedirs(config.ruta_fotos, exist_ok=True)
    os.makedirs(config.ruta_audios, exist_ok=True)
    os.makedirs(config.ruta_trazas, exist_ok=True)
    os.makedirs(config.ruta_temporales, exist_ok=True)


def conectar(config: Config) -> sqlite3.Connection:
    conexion = sqlite3.connect(config.ruta_sqlite, check_same_thread=False)
    conexion.row_factory = sqlite3.Row
    conexion.execute("PRAGMA foreign_keys = ON")
    conexion.execute("PRAGMA journal_mode = WAL")
    return conexion


def _columnas(conexion: sqlite3.Connection, tabla: str) -> set[str]:
    return {fila[1] for fila in conexion.execute(f"PRAGMA table_info({tabla})")}


def _agregar_columna(conexion: sqlite3.Connection, tabla: str, columna: str, definicion: str) -> None:
    if columna not in _columnas(conexion, tabla):
        conexion.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {definicion}")


def migrar(conexion: sqlite3.Connection) -> None:
    """Add columns that older databases do not have. Existing rows stay valid."""
    if "autoriza_audio" not in _columnas(conexion, "aceptaciones"):
        # DEFAULT 0 keeps rows accepted before audio consent existed.
        conexion.execute(
            "ALTER TABLE aceptaciones ADD COLUMN autoriza_audio INTEGER NOT NULL DEFAULT 0"
        )
    # Null procesado_en means the row is still pending. Existing rows stay pending.
    for tabla in ("fotos", "audios", "trazas"):
        if tabla not in {fila[0] for fila in conexion.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
            continue
        _agregar_columna(conexion, tabla, "procesado_en", "TEXT")
        _agregar_columna(conexion, tabla, "procesado_por", "INTEGER")
        _agregar_columna(conexion, tabla, "motivo_procesado", "TEXT")
    _agregar_columna(conexion, "fotos", "difuminado_ok", "INTEGER")
    _agregar_columna(conexion, "fotos", "publicada_en", "TEXT")
    # New emergency tables. Existing photo, audio, and trace rows stay untouched.
    conexion.executescript(
        """
        CREATE TABLE IF NOT EXISTS emergencias (
            id INTEGER PRIMARY KEY,
            clave TEXT NOT NULL UNIQUE,
            nombre TEXT NOT NULL,
            abierta_en TEXT NOT NULL,
            abierta_por INTEGER NOT NULL,
            cerrada_en TEXT,
            cerrada_por INTEGER
        );
        CREATE TABLE IF NOT EXISTS temporales (
            id INTEGER PRIMARY KEY,
            id_publico TEXT NOT NULL UNIQUE,
            emergencia_id INTEGER NOT NULL,
            osm_id INTEGER NOT NULL,
            tipo TEXT NOT NULL,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            fecha_observacion TEXT NOT NULL,
            nota TEXT,
            foto_ruta TEXT,
            regiones_difuminadas INTEGER,
            difuminado_ok INTEGER,
            estado TEXT NOT NULL,
            verificado_en TEXT,
            verificado_por INTEGER,
            caduca_en TEXT,
            guardado_en TEXT NOT NULL,
            FOREIGN KEY (emergencia_id) REFERENCES emergencias(id)
        );
        CREATE INDEX IF NOT EXISTS idx_temporales_emergencia ON temporales (emergencia_id, estado);
        CREATE INDEX IF NOT EXISTS idx_temporales_usuario ON temporales (osm_id, guardado_en);
        CREATE INDEX IF NOT EXISTS idx_temporales_publico ON temporales (id_publico);
        CREATE INDEX IF NOT EXISTS idx_emergencias_abierta ON emergencias (cerrada_en);
        """
    )
    conexion.commit()


def inicializar(config: Config) -> sqlite3.Connection:
    preparar_directorios(config)
    conexion = conectar(config)
    conexion.executescript(ESQUEMA)
    conexion.commit()
    migrar(conexion)
    return conexion


@contextmanager
def transaccion(conexion: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    try:
        yield conexion
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise


def espacio_usado_bytes(config: Config) -> int:
    total = 0
    if os.path.isfile(config.ruta_sqlite):
        total += os.path.getsize(config.ruta_sqlite)
    for raiz in (config.ruta_fotos, config.ruta_audios, config.ruta_trazas, config.ruta_temporales):
        if not os.path.isdir(raiz):
            continue
        for dirpath, _dirnames, filenames in os.walk(raiz):
            for nombre in filenames:
                ruta = os.path.join(dirpath, nombre)
                try:
                    total += os.path.getsize(ruta)
                except OSError:
                    continue
    return total
