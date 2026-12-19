"""OSM bearer identity with an in-memory cache. The token is never stored."""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass

import httpx
from fastapi import HTTPException, Request

from receptor.config import Config

log = logging.getLogger("receptor")

CACHE_SEGUNDOS = 10 * 60


@dataclass(frozen=True)
class Identidad:
    osm_id: int
    osm_usuario: str


class CacheIdentidad:
    def __init__(self) -> None:
        self._datos: dict[str, tuple[float, Identidad]] = {}

    def obtener(self, clave: str) -> Identidad | None:
        item = self._datos.get(clave)
        if item is None:
            return None
        caduca, identidad = item
        if caduca < time.monotonic():
            self._datos.pop(clave, None)
            return None
        return identidad

    def guardar(self, clave: str, identidad: Identidad) -> None:
        self._datos[clave] = (time.monotonic() + CACHE_SEGUNDOS, identidad)

    def limpiar(self) -> None:
        self._datos.clear()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _extraer_bearer(request: Request) -> str:
    cabecera = request.headers.get("authorization", "")
    if not cabecera.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Falta el token de OpenStreetMap.")
    token = cabecera[7:].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Falta el token de OpenStreetMap.")
    return token


def consultar_osm(config: Config, token: str) -> Identidad:
    url = f"{config.osm_api_base}/api/0.6/user/details.json"
    try:
        respuesta = httpx.get(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "User-Agent": config.user_agent,
                "Accept": "application/json",
            },
            timeout=10.0,
        )
    except httpx.HTTPError:
        log.warning("osm_identity_unreachable")
        raise HTTPException(
            status_code=503,
            detail="No se pudo comprobar la identidad con OpenStreetMap. Intente más tarde.",
        )
    if respuesta.status_code in (401, 403):
        log.info("osm_identity_rejected status=%s", respuesta.status_code)
        raise HTTPException(status_code=401, detail="OpenStreetMap rechazó el token.")
    if respuesta.status_code != 200:
        log.warning("osm_identity_unexpected status=%s", respuesta.status_code)
        raise HTTPException(
            status_code=503,
            detail="No se pudo comprobar la identidad con OpenStreetMap. Intente más tarde.",
        )
    try:
        cuerpo = respuesta.json()
        usuario = cuerpo["user"]
        osm_id = int(usuario["id"])
        nombre = str(usuario["display_name"])
    except (ValueError, KeyError, TypeError):
        log.warning("osm_identity_bad_payload")
        raise HTTPException(
            status_code=503,
            detail="No se pudo comprobar la identidad con OpenStreetMap. Intente más tarde.",
        )
    return Identidad(osm_id=osm_id, osm_usuario=nombre)


def resolver_identidad(request: Request) -> Identidad:
    config: Config = request.app.state.config
    cache: CacheIdentidad = request.app.state.cache_identidad
    token = _extraer_bearer(request)
    clave = hash_token(token)
    cached = cache.obtener(clave)
    if cached is not None:
        identidad = cached
    else:
        identidad = consultar_osm(config, token)
        cache.guardar(clave, identidad)
    request.state.identidad = identidad
    return identidad
