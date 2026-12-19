"""Privacy acceptance records. The OSM token is never stored."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from receptor.identidad import Identidad
from receptor.limites import identidad_api

router = APIRouter()


class AceptacionEntrada(BaseModel):
    version_texto: str = Field(min_length=1)
    version_app: str = Field(min_length=1)
    autoriza_audio: bool = False


def ahora_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def aceptacion_vigente(conexion, osm_id: int, version_texto: str):
    fila = conexion.execute(
        """
        SELECT * FROM aceptaciones
        WHERE osm_id = ? AND version_texto = ? AND revocada = 0
        ORDER BY fecha_utc DESC, id DESC
        LIMIT 1
        """,
        (osm_id, version_texto),
    ).fetchone()
    return fila


def ultima_aceptacion(conexion, osm_id: int):
    return conexion.execute(
        """
        SELECT * FROM aceptaciones
        WHERE osm_id = ?
        ORDER BY fecha_utc DESC, id DESC
        LIMIT 1
        """,
        (osm_id,),
    ).fetchone()


def fila_publica(fila) -> dict:
    autoriza = False
    if "autoriza_audio" in fila.keys():
        autoriza = bool(fila["autoriza_audio"])
    return {
        "id": fila["id"],
        "osm_id": fila["osm_id"],
        "osm_usuario": fila["osm_usuario"],
        "fecha_utc": fila["fecha_utc"],
        "version_texto": fila["version_texto"],
        "version_app": fila["version_app"],
        "revocada": bool(fila["revocada"]),
        "autoriza_audio": autoriza,
    }


def aceptacion_con_audio(conexion, osm_id: int, version_texto: str):
    fila = aceptacion_vigente(conexion, osm_id, version_texto)
    if fila is None:
        return None
    if "autoriza_audio" not in fila.keys() or not fila["autoriza_audio"]:
        return None
    return fila


@router.post("/v1/aceptaciones")
def crear_aceptacion(
    cuerpo: AceptacionEntrada,
    request: Request,
    identidad: Identidad = Depends(identidad_api),
) -> dict:
    config = request.app.state.config
    if cuerpo.version_texto != config.texto_aceptacion_version:
        raise HTTPException(
            status_code=400,
            detail="La versión del texto de aceptación no es la vigente.",
        )
    conexion = request.app.state.db
    existente = aceptacion_vigente(conexion, identidad.osm_id, cuerpo.version_texto)
    if existente is not None:
        # A later consent can add audio without replacing the photo acceptance.
        if cuerpo.autoriza_audio and not existente["autoriza_audio"]:
            conexion.execute(
                "UPDATE aceptaciones SET autoriza_audio = 1 WHERE id = ?",
                (existente["id"],),
            )
            conexion.commit()
            existente = aceptacion_vigente(conexion, identidad.osm_id, cuerpo.version_texto)
        return {
            "version_texto": existente["version_texto"],
            "fecha_utc": existente["fecha_utc"],
            "autoriza_audio": bool(existente["autoriza_audio"]),
        }
    fecha = ahora_utc()
    conexion.execute(
        """
        INSERT INTO aceptaciones (
            osm_id, osm_usuario, fecha_utc, version_texto, version_app, revocada, autoriza_audio
        )
        VALUES (?, ?, ?, ?, ?, 0, ?)
        """,
        (
            identidad.osm_id,
            identidad.osm_usuario,
            fecha,
            cuerpo.version_texto,
            cuerpo.version_app,
            1 if cuerpo.autoriza_audio else 0,
        ),
    )
    conexion.commit()
    return {
        "version_texto": cuerpo.version_texto,
        "fecha_utc": fecha,
        "autoriza_audio": bool(cuerpo.autoriza_audio),
    }


@router.get("/v1/aceptaciones/mia")
def mi_aceptacion(
    request: Request,
    identidad: Identidad = Depends(identidad_api),
) -> dict:
    fila = ultima_aceptacion(request.app.state.db, identidad.osm_id)
    if fila is None:
        return {"aceptacion": None}
    return {"aceptacion": fila_publica(fila)}
