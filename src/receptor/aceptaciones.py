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
    return {
        "id": fila["id"],
        "osm_id": fila["osm_id"],
        "osm_usuario": fila["osm_usuario"],
        "fecha_utc": fila["fecha_utc"],
        "version_texto": fila["version_texto"],
        "version_app": fila["version_app"],
        "revocada": bool(fila["revocada"]),
    }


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
        return {
            "version_texto": existente["version_texto"],
            "fecha_utc": existente["fecha_utc"],
        }
    fecha = ahora_utc()
    conexion.execute(
        """
        INSERT INTO aceptaciones (osm_id, osm_usuario, fecha_utc, version_texto, version_app, revocada)
        VALUES (?, ?, ?, ?, ?, 0)
        """,
        (
            identidad.osm_id,
            identidad.osm_usuario,
            fecha,
            cuerpo.version_texto,
            cuerpo.version_app,
        ),
    )
    conexion.commit()
    return {"version_texto": cuerpo.version_texto, "fecha_utc": fecha}


@router.get("/v1/aceptaciones/mia")
def mi_aceptacion(
    request: Request,
    identidad: Identidad = Depends(identidad_api),
) -> dict:
    fila = ultima_aceptacion(request.app.state.db, identidad.osm_id)
    if fila is None:
        return {"aceptacion": None}
    return {"aceptacion": fila_publica(fila)}
