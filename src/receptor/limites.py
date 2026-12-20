"""Per-user daily cap, disk cap, allowlist, and per-IP rate limit."""

from __future__ import annotations

import ipaddress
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


def _redes_confianza(config: Config) -> list:
    redes = []
    for bruto in config.proxies_de_confianza:
        try:
            redes.append(ipaddress.ip_network(bruto, strict=False))
        except ValueError:
            continue
    return redes


def _ip_parseada(valor: str) -> str | None:
    texto = valor.strip()
    if not texto:
        return None
    if texto.startswith("[") and "]" in texto:
        texto = texto[1 : texto.index("]")]
    try:
        return str(ipaddress.ip_address(texto))
    except ValueError:
        pass
    if texto.count(":") == 1:
        host, _, _puerto = texto.partition(":")
        try:
            return str(ipaddress.ip_address(host))
        except ValueError:
            return None
    return None


def _peer_de_confianza(peer: str, config: Config) -> bool:
    ip_peer = _ip_parseada(peer)
    if ip_peer is None:
        return False
    direccion = ipaddress.ip_address(ip_peer)
    return any(direccion in red for red in _redes_confianza(config))


def _ultimo_salto_valido(cabecera: str, config: Config) -> str | None:
    saltos = [_ip_parseada(parte) for parte in cabecera.split(",")]
    validos = [salto for salto in saltos if salto]
    if not validos:
        return None
    redes = _redes_confianza(config)
    # Walk from the right and skip hops that are themselves trusted proxies.
    for salto in reversed(validos):
        direccion = ipaddress.ip_address(salto)
        if any(direccion in red for red in redes):
            continue
        return salto
    return validos[-1]


def ip_de(request: Request) -> str:
    peer = request.client.host if request.client and request.client.host else ""
    config: Config = request.app.state.config
    if peer and _peer_de_confianza(peer, config):
        cf = request.headers.get("cf-connecting-ip")
        if cf:
            ip_cf = _ip_parseada(cf)
            if ip_cf:
                return ip_cf
        xff = request.headers.get("x-forwarded-for")
        if xff:
            ip_xff = _ultimo_salto_valido(xff, config)
            if ip_xff:
                return ip_xff
    if peer:
        return peer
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


def audios_hoy(conexion, osm_id: int) -> int:
    hoy = datetime.now(BOGOTA).date()
    filas = conexion.execute(
        "SELECT guardado_en FROM audios WHERE osm_id = ?",
        (osm_id,),
    ).fetchall()
    return sum(1 for fila in filas if _fecha_bogota(fila["guardado_en"]) == hoy)


def comprobar_tope_diario_audios(conexion, config: Config, osm_id: int) -> None:
    if audios_hoy(conexion, osm_id) >= config.max_audios_dia:
        raise HTTPException(
            status_code=429,
            detail="Alcanzó el tope de audios de hoy. Los audios ya guardados se conservan.",
        )


def trazas_hoy(conexion, osm_id: int) -> int:
    hoy = datetime.now(BOGOTA).date()
    filas = conexion.execute(
        "SELECT guardado_en FROM trazas WHERE osm_id = ?",
        (osm_id,),
    ).fetchall()
    return sum(1 for fila in filas if _fecha_bogota(fila["guardado_en"]) == hoy)


def comprobar_tope_diario_trazas(conexion, config: Config, osm_id: int) -> None:
    if trazas_hoy(conexion, osm_id) >= config.max_trazas_dia:
        raise HTTPException(
            status_code=429,
            detail="Alcanzó el tope de trazas de hoy. Las trazas ya guardadas se conservan.",
        )


def comprobar_tope_disco(config: Config, bytes_nuevos: int) -> None:
    usado = espacio_usado_bytes(config)
    tope = int(config.max_gb * 1024 * 1024 * 1024)
    if usado + bytes_nuevos > tope:
        raise HTTPException(
            status_code=507,
            detail="No hay espacio suficiente para guardar otro archivo. No se borró nada antiguo.",
        )
