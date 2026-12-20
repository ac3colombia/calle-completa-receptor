"""Country lookup from a changeset bounding box.

StreetComplete assigns a country from the center of the changeset rectangle.
The polygons here are the country features of that same boundaries set, without
subdivisions. Rankings are not computed from this table.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_ARCHIVO = Path(__file__).resolve().parent / "limites_paises.json"


def _anillo_bbox(anillo: list) -> tuple[float, float, float, float]:
    xs = [punto[0] for punto in anillo]
    ys = [punto[1] for punto in anillo]
    return min(xs), min(ys), max(xs), max(ys)


def _en_anillo(lon: float, lat: float, anillo: list) -> bool:
    dentro = False
    j = len(anillo) - 1
    for i, (xi, yi) in enumerate(anillo):
        xj, yj = anillo[j]
        if (yi > lat) != (yj > lat):
            corte = (xj - xi) * (lat - yi) / ((yj - yi) or 1e-18) + xi
            if lon < corte:
                dentro = not dentro
        j = i
    return dentro


def _en_poligono(lon: float, lat: float, poligono: list) -> bool:
    if not poligono or not _en_anillo(lon, lat, poligono[0]):
        return False
    return not any(_en_anillo(lon, lat, hueco) for hueco in poligono[1:])


@lru_cache(maxsize=1)
def _paises() -> list[dict]:
    bruto = json.loads(_ARCHIVO.read_text(encoding="utf-8"))
    cargados = []
    for item in bruto.get("countries") or []:
        poligonos = item.get("polygons") or []
        if not item.get("id") or not poligonos:
            continue
        cajas = []
        for poligono in poligonos:
            if poligono and poligono[0]:
                cajas.append(_anillo_bbox(poligono[0]))
            else:
                cajas.append((1.0, 1.0, -1.0, -1.0))
        cargados.append({"id": str(item["id"]), "polygons": poligonos, "bboxes": cajas})
    return cargados


def pais_en(lon: float, lat: float) -> str | None:
    """Return the ISO 3166-1 alpha-2 country at this point, if a polygon contains it."""
    for pais in _paises():
        for poligono, caja in zip(pais["polygons"], pais["bboxes"]):
            min_lon, min_lat, max_lon, max_lat = caja
            if lon < min_lon or lon > max_lon or lat < min_lat or lat > max_lat:
                continue
            if _en_poligono(lon, lat, poligono):
                return pais["id"]
    return None


def _flotante(valor) -> float | None:
    try:
        return float(valor)
    except (TypeError, ValueError):
        return None


def _signo(valor: float) -> float:
    if valor > 0:
        return 1.0
    if valor < 0:
        return -1.0
    return 0.0


def centro_changeset(item: dict) -> tuple[float, float] | None:
    """Center of the changeset box. A box that crosses the antimeridian uses max_lon."""
    min_lat = _flotante(item.get("min_lat"))
    max_lat = _flotante(item.get("max_lat"))
    min_lon = _flotante(item.get("min_lon"))
    max_lon = _flotante(item.get("max_lon"))
    if None in (min_lat, max_lat, min_lon, max_lon):
        return None
    lat = (min_lat + max_lat) / 2
    if _signo(max_lon) != _signo(min_lon):
        lon = max_lon
    else:
        lon = (min_lon + max_lon) / 2
    return lon, lat


def pais_de_changeset(item: dict) -> str | None:
    centro = centro_changeset(item)
    if centro is None:
        return None
    return pais_en(centro[0], centro[1])
