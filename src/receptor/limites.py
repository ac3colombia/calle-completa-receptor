"""Per-user daily cap, disk cap, allowlist, and per-IP rate limit."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Request

from receptor.config import Config
from receptor.db import espacio_usado_bytes
from receptor.identidad import Identidad, resolver_identidad

BOGOTA = ZoneInfo("America/Bogota")


class LimiteIP:
    def __init__(self) -> None:
        self._eventos: dict[str, deque[float]] = defaultdict(deque)

    def comprobar(self, ip: str, tope: int) -> None:
        ahora = time.monotonic()
        ventana = self._eventos[ip]
        while ventana and ahora - ventana[0] >= 60:
            ventana.popleft()
        if len(ventana) >= tope:
            raise HTTPException(
                status_code=429,
                detail="Demasiadas peticiones desde esta dirección. Espere un minuto.",
            )
        ventana.append(ahora)


def ip_de(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "desconocida"


def comprobar_limite_ip(request: Request) -> None:
    config: Config = request.app.state.config
    request.app.state.limite_ip.comprobar(ip_de(request), config.limite_ip_por_minuto)


def identidad_api(request: Request) -> Identidad:
    comprobar_limite_ip(request)
    identidad = resolver_identidad(request)
    permitidos = request.app.state.config.usuarios_permitidos
    if permitidos and identidad.osm_id not in permitidos:
        raise HTTPException(
            status_code=403,
            detail="Este usuario de OpenStreetMap no está autorizado a usar el servicio.",
        )
    return identidad


def _fecha_bogota(iso_utc: str):
    texto = iso_utc.replace("Z", "+00:00")
    momento = datetime.fromisoformat(texto)
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=timezone.utc)
    return momento.astimezone(BOGOTA).date()


def fotos_hoy(conexion, osm_id: int) -> int:
    hoy = datetime.now(BOGOTA).date()
    filas = conexion.execute(
        "SELECT guardado_en FROM fotos WHERE osm_id = ?",
        (osm_id,),
    ).fetchall()
    return sum(1 for fila in filas if _fecha_bogota(fila["guardado_en"]) == hoy)


def comprobar_tope_diario(conexion, config: Config, osm_id: int) -> None:
    if fotos_hoy(conexion, osm_id) >= config.max_fotos_dia:
        raise HTTPException(
            status_code=429,
            detail="Alcanzó el tope de fotos de hoy. Las fotos ya guardadas se conservan.",
        )


def comprobar_tope_disco(config: Config, bytes_nuevos: int) -> None:
    usado = espacio_usado_bytes(config)
    tope = int(config.max_gb * 1024 * 1024 * 1024)
    if usado + bytes_nuevos > tope:
        raise HTTPException(
            status_code=507,
            detail="No hay espacio suficiente para guardar otra foto. No se borró nada antiguo.",
        )
