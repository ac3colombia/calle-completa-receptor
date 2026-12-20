"""Coordinator mapathon report: overlays, counts, approximate area, changeset summary."""

from __future__ import annotations

import math
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from receptor.auditoria import registrar
from receptor.changesets import resumen_para_reporte
from receptor.coordinacion import (
    _consultar_audios,
    _consultar_fotos,
    _consultar_trazas,
    autorizado_para_coordinar,
    sesion_actual,
)
from receptor.procesado import oculto

router = APIRouter()
plantillas = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "plantillas"))
plantillas.env.autoescape = True
_RAIZ = Path(__file__).resolve().parent / "plantillas"
_CSS = (_RAIZ / "reporte.css").read_bytes()
_JS = (_RAIZ / "reporte.js").read_bytes()
# Tiles come from OSM; the map script positions tiles and markers with inline styles.
CSP_REPORTE = (
    "default-src 'self'; img-src 'self' https://tile.openstreetmap.org; "
    "style-src 'self' 'unsafe-inline'"
)
FECHA_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TOPE_DIAS = 31
MAX_PUNTOS_MAPA = 400


def _pagina(request: Request, nombre: str, contexto: dict):
    respuesta = plantillas.TemplateResponse(request, nombre, contexto)
    respuesta.headers["Content-Security-Policy"] = CSP_REPORTE
    return respuesta


def _sesion_o_entrada(request: Request):
    sesion = sesion_actual(request)
    if sesion is None:
        return None
    if not autorizado_para_coordinar(request.app.state.config, sesion["osm_id"]):
        raise HTTPException(status_code=403, detail="Esta cuenta no está en la lista de coordinadores.")
    return sesion


def _fecha_valida(valor: str | None) -> str | None:
    if not valor:
        return None
    texto = valor.strip()
    if not FECHA_RE.match(texto):
        return None
    try:
        datetime.strptime(texto, "%Y-%m-%d")
    except ValueError:
        return None
    return texto


def _rango(fecha_desde: str, fecha_hasta: str) -> str | None:
    inicio = datetime.strptime(fecha_desde, "%Y-%m-%d").date()
    fin = datetime.strptime(fecha_hasta, "%Y-%m-%d").date()
    if fin < inicio:
        return "La fecha hasta no puede ser anterior a la fecha desde."
    if (fin - inicio) > timedelta(days=TOPE_DIAS - 1):
        return f"El período del mapatón admite como máximo {TOPE_DIAS} días."
    return None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if tag.startswith("{") else tag


def _puntos_gpx(ruta: str) -> list[list[float]]:
    if not ruta or not os.path.isfile(ruta):
        return []
    try:
        raiz = ET.parse(ruta).getroot()
    except (ET.ParseError, OSError):
        return []
    puntos: list[list[float]] = []
    for elemento in raiz.iter():
        if _local(elemento.tag) not in {"trkpt", "rtept"}:
            continue
        try:
            lat = float(elemento.get("lat"))
            lon = float(elemento.get("lon"))
        except (TypeError, ValueError):
            continue
        puntos.append([lat, lon])
    if len(puntos) > MAX_PUNTOS_MAPA:
        paso = math.ceil(len(puntos) / MAX_PUNTOS_MAPA)
        recorte = puntos[::paso]
        if recorte[-1] != puntos[-1]:
            recorte.append(puntos[-1])
        puntos = recorte
    return puntos


def _bbox_vacio() -> dict:
    return {"lat_min": None, "lat_max": None, "lon_min": None, "lon_max": None}


def _ampliar(bbox: dict, lat: float, lon: float) -> None:
    bbox["lat_min"] = lat if bbox["lat_min"] is None else min(bbox["lat_min"], lat)
    bbox["lat_max"] = lat if bbox["lat_max"] is None else max(bbox["lat_max"], lat)
    bbox["lon_min"] = lon if bbox["lon_min"] is None else min(bbox["lon_min"], lon)
    bbox["lon_max"] = lon if bbox["lon_max"] is None else max(bbox["lon_max"], lon)


def area_aproximada_km2(bbox: dict) -> float | None:
    if bbox["lat_min"] is None:
        return None
    alto = abs(bbox["lat_max"] - bbox["lat_min"]) * 111.32
    medio = (bbox["lat_min"] + bbox["lat_max"]) / 2
    ancho = abs(bbox["lon_max"] - bbox["lon_min"]) * 111.32 * math.cos(math.radians(medio))
    return round(alto * ancho, 3)


def _filtros_fecha(fecha_desde: str, fecha_hasta: str) -> dict:
    return {
        "fecha_desde": fecha_desde,
        "fecha_hasta": fecha_hasta,
        "lat_min": None,
        "lat_max": None,
        "lon_min": None,
        "lon_max": None,
        "estado": None,
    }


@router.get("/coordinacion/reporte.css")
def hoja_reporte() -> Response:
    return Response(content=_CSS, media_type="text/css; charset=utf-8")


@router.get("/coordinacion/reporte.js")
def script_reporte() -> Response:
    return Response(content=_JS, media_type="application/javascript; charset=utf-8")


@router.get("/coordinacion/reporte")
def pagina_reporte(request: Request):
    sesion = _sesion_o_entrada(request)
    if sesion is None:
        return RedirectResponse("/coordinacion", status_code=302)
    fecha_desde = _fecha_valida(request.query_params.get("fecha_desde"))
    fecha_hasta = _fecha_valida(request.query_params.get("fecha_hasta"))
    aviso_rango = None
    capas = {"trazas": [], "fotos": [], "audios": [], "bbox": _bbox_vacio()}
    conteos = {"fotos": 0, "audios": 0, "trazas": 0, "usuarios": 0}
    area = None
    changesets = None
    if request.query_params.get("fecha_desde") and not fecha_desde:
        aviso_rango = "Las fechas deben estar en AAAA-MM-DD."
    elif request.query_params.get("fecha_hasta") and not fecha_hasta:
        aviso_rango = "Las fechas deben estar en AAAA-MM-DD."
    elif fecha_desde and fecha_hasta:
        aviso_rango = _rango(fecha_desde, fecha_hasta)
    if fecha_desde and fecha_hasta and aviso_rango is None:
        filtros = _filtros_fecha(fecha_desde, fecha_hasta)
        conexion = request.app.state.db
        fotos = [fila for fila in _consultar_fotos(conexion, filtros) if not oculto(fila)]
        audios = [fila for fila in _consultar_audios(conexion, filtros) if not oculto(fila)]
        trazas = [fila for fila in _consultar_trazas(conexion, filtros) if not oculto(fila)]
        bbox = _bbox_vacio()
        usuarios: set[int] = set()
        for fila in fotos:
            usuarios.add(int(fila["osm_id"]))
            _ampliar(bbox, float(fila["lat"]), float(fila["lon"]))
            capas["fotos"].append(
                {
                    "id": int(fila["id"]),
                    "osm_id": int(fila["osm_id"]),
                    "lat": float(fila["lat"]),
                    "lon": float(fila["lon"]),
                    "tiene_imagen": bool(fila["ruta"] and os.path.isfile(fila["ruta"])),
                }
            )
        for fila in audios:
            usuarios.add(int(fila["osm_id"]))
            _ampliar(bbox, float(fila["lat"]), float(fila["lon"]))
            capas["audios"].append(
                {
                    "id": int(fila["id"]),
                    "osm_id": int(fila["osm_id"]),
                    "lat": float(fila["lat"]),
                    "lon": float(fila["lon"]),
                    "tiene_archivo": bool(fila["ruta"]),
                    "tiene_texto": bool(fila["texto"]),
                }
            )
        for fila in trazas:
            usuarios.add(int(fila["osm_id"]))
            _ampliar(bbox, float(fila["lat_min"]), float(fila["lon_min"]))
            _ampliar(bbox, float(fila["lat_max"]), float(fila["lon_max"]))
            capas["trazas"].append(
                {
                    "id": int(fila["id"]),
                    "osm_id": int(fila["osm_id"]),
                    "puntos": _puntos_gpx(fila["ruta"]),
                }
            )
        capas["bbox"] = bbox
        conteos = {
            "fotos": len(fotos),
            "audios": len(audios),
            "trazas": len(trazas),
            "usuarios": len(usuarios),
        }
        area = area_aproximada_km2(bbox)
        changesets = resumen_para_reporte(
            conexion, request.app.state.config, fecha_desde, fecha_hasta
        )
        registrar(
            conexion,
            sesion["osm_id"],
            "reporte_mapaton",
            detalle=f"fecha_desde={fecha_desde},fecha_hasta={fecha_hasta}",
        )
    return _pagina(
        request,
        "reporte.html",
        {
            "osm_id": int(sesion["osm_id"]),
            "fecha_desde": fecha_desde or (request.query_params.get("fecha_desde") or ""),
            "fecha_hasta": fecha_hasta or (request.query_params.get("fecha_hasta") or ""),
            "aviso_rango": aviso_rango,
            "conteos": conteos,
            "area_km2": area,
            "bbox": capas["bbox"],
            "capas": capas,
            "changesets": changesets,
            "csrf": sesion["csrf"],
        },
    )
