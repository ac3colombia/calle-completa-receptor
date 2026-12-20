"""Read-only download and cache of public Calle Completa changeset summaries.

The server never creates, closes, or edits changesets. It only GETs public OSM data.
"""

from __future__ import annotations

import json
import logging
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx

from receptor.config import Config
from receptor.procesado import ahora_utc, parse_utc

log = logging.getLogger("receptor")

CACHE_SEGUNDOS = 15 * 60
TOPE_PAGINAS = 20
TOPE_DESCARGAS = 200
LIMITE_PAGINA = 100


def es_changeset_calle_completa(tags: dict) -> bool:
    """A changeset counts when any Calle Completa mark the app already writes is present."""
    created_by = str(tags.get("created_by") or "")
    hashtags = str(tags.get("hashtags") or "")
    quest_type = str(tags.get("CalleCompleta:quest_type") or "").strip()
    return (
        created_by.startswith("CalleCompleta")
        or "CalleCompleta" in hashtags
        or bool(quest_type)
    )


def tags_de(changeset: dict) -> dict:
    bruto = changeset.get("tags") or {}
    if isinstance(bruto, dict):
        return {str(clave): str(valor) for clave, valor in bruto.items()}
    tags = {}
    if isinstance(bruto, list):
        for item in bruto:
            if isinstance(item, dict) and "k" in item:
                tags[str(item["k"])] = str(item.get("v") or "")
    return tags


def entero(valor, defecto: int = 0) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return defecto


def osm_get(config: Config, ruta: str, params: dict | None = None) -> httpx.Response:
    consulta = f"?{urlencode(params)}" if params else ""
    url = f"{config.osm_api_base}{ruta}{consulta}"
    return httpx.get(
        url,
        headers={
            "User-Agent": config.user_agent,
            "Accept": "application/json, application/xml;q=0.9, */*;q=0.8",
        },
        timeout=15.0,
    )


def _listar_pagina(config: Config, fecha_desde: str, fecha_hasta_exclusive: str, hasta_creado: str | None) -> list[dict]:
    params = {
        "from": f"{fecha_desde}T00:00:00Z",
        "to": hasta_creado or f"{fecha_hasta_exclusive}T00:00:00Z",
        "limit": str(LIMITE_PAGINA),
    }
    respuesta = osm_get(config, "/api/0.6/changesets.json", params)
    if respuesta.status_code != 200:
        raise RuntimeError(f"changeset_list_status_{respuesta.status_code}")
    cuerpo = respuesta.json()
    items = cuerpo.get("changesets") or []
    if not isinstance(items, list):
        raise RuntimeError("changeset_list_bad_payload")
    return items


def _siguiente_dia(fecha: str) -> str:
    dia = datetime.strptime(fecha, "%Y-%m-%d").date()
    return (dia + timedelta(days=1)).isoformat()


def _contar_osc(xml_bytes: bytes) -> dict:
    conteos = {
        "nodos_creados": 0,
        "vias_creadas": 0,
        "relaciones_creadas": 0,
        "nodos_modificados": 0,
        "vias_modificadas": 0,
        "relaciones_modificadas": 0,
        "nodos_borrados": 0,
        "vias_borradas": 0,
        "relaciones_borradas": 0,
    }
    raiz = ET.fromstring(xml_bytes)
    mapa = {
        "create": ("nodos_creados", "vias_creadas", "relaciones_creadas"),
        "modify": ("nodos_modificados", "vias_modificadas", "relaciones_modificadas"),
        "delete": ("nodos_borrados", "vias_borradas", "relaciones_borradas"),
    }
    for hijo in list(raiz):
        clave = hijo.tag.rsplit("}", 1)[-1]
        if clave not in mapa:
            continue
        n_clave, w_clave, r_clave = mapa[clave]
        for elemento in list(hijo):
            tipo = elemento.tag.rsplit("}", 1)[-1]
            if tipo == "node":
                conteos[n_clave] += 1
            elif tipo == "way":
                conteos[w_clave] += 1
            elif tipo == "relation":
                conteos[r_clave] += 1
    return conteos


def _descargar_osc(config: Config, changeset_id: int) -> dict | None:
    respuesta = osm_get(config, f"/api/0.6/changeset/{changeset_id}/download")
    if respuesta.status_code != 200:
        log.warning("changeset_download_failed id=%s status=%s", changeset_id, respuesta.status_code)
        return None
    try:
        return _contar_osc(respuesta.content)
    except ET.ParseError:
        log.warning("changeset_download_bad_xml id=%s", changeset_id)
        return None


def _resumen_vacio() -> dict:
    return {
        "changesets": 0,
        "changes_count": 0,
        "created_count": 0,
        "modified_count": 0,
        "deleted_count": 0,
        "descargas_ok": 0,
        "descargas_fallidas": 0,
        "por_tipo_pregunta": {},
        "elementos": {},
        "ids": [],
        "truncado": False,
    }


def descargar_resumen(config: Config, fecha_desde: str, fecha_hasta: str) -> dict:
    """Fetch public changeset metadata and contents. GET only."""
    hasta_exclusive = _siguiente_dia(fecha_hasta)
    vistos: set[int] = set()
    coincidencias: list[dict] = []
    hasta_creado = None
    truncado = False
    for pagina in range(TOPE_PAGINAS):
        items = _listar_pagina(config, fecha_desde, hasta_exclusive, hasta_creado)
        if not items:
            break
        nuevos = 0
        mas_viejo = None
        for item in items:
            changeset_id = entero(item.get("id"), 0)
            if changeset_id <= 0 or changeset_id in vistos:
                continue
            vistos.add(changeset_id)
            nuevos += 1
            creado = str(item.get("created_at") or "")
            if creado and (mas_viejo is None or creado < mas_viejo):
                mas_viejo = creado
            creado_dia = creado[:10] if len(creado) >= 10 else ""
            if creado_dia and (creado_dia < fecha_desde or creado_dia > fecha_hasta):
                continue
            tags = tags_de(item)
            if es_changeset_calle_completa(tags):
                coincidencias.append({"item": item, "tags": tags})
        if len(items) < LIMITE_PAGINA or nuevos == 0 or not mas_viejo:
            break
        hasta_creado = mas_viejo
        if pagina == TOPE_PAGINAS - 1:
            truncado = True

    resumen = _resumen_vacio()
    resumen["truncado"] = truncado
    elementos = {
        "nodos_creados": 0,
        "vias_creadas": 0,
        "relaciones_creadas": 0,
        "nodos_modificados": 0,
        "vias_modificadas": 0,
        "relaciones_modificadas": 0,
        "nodos_borrados": 0,
        "vias_borradas": 0,
        "relaciones_borradas": 0,
    }
    por_pregunta: dict[str, int] = {}
    descargas = 0
    for coincidencia in coincidencias:
        item = coincidencia["item"]
        tags = coincidencia["tags"]
        changeset_id = entero(item.get("id"))
        resumen["changesets"] += 1
        resumen["changes_count"] += entero(item.get("changes_count"))
        resumen["created_count"] += entero(item.get("created_count"))
        resumen["modified_count"] += entero(item.get("modified_count"))
        resumen["deleted_count"] += entero(item.get("deleted_count"))
        resumen["ids"].append(changeset_id)
        pregunta = tags.get("CalleCompleta:quest_type") or "sin_tipo"
        # Same unit as the personal stats profile: sum of changes_count.
        por_pregunta[pregunta] = por_pregunta.get(pregunta, 0) + entero(item.get("changes_count"))
        if descargas >= TOPE_DESCARGAS:
            resumen["descargas_fallidas"] += 1
            continue
        descargas += 1
        conteo = _descargar_osc(config, changeset_id)
        if conteo is None:
            resumen["descargas_fallidas"] += 1
            continue
        resumen["descargas_ok"] += 1
        for clave, valor in conteo.items():
            elementos[clave] += valor
    resumen["por_tipo_pregunta"] = por_pregunta
    resumen["elementos"] = elementos
    return resumen


def _cache_vigente(actualizado_en: str) -> bool:
    try:
        edad = datetime.now(timezone.utc) - parse_utc(actualizado_en)
    except ValueError:
        return False
    return edad.total_seconds() < CACHE_SEGUNDOS


def leer_cache(conexion, fecha_desde: str, fecha_hasta: str):
    return conexion.execute(
        """
        SELECT actualizado_en, resumen_json, error
        FROM resumen_changesets
        WHERE fecha_desde = ? AND fecha_hasta = ?
        """,
        (fecha_desde, fecha_hasta),
    ).fetchone()


def guardar_cache(conexion, fecha_desde: str, fecha_hasta: str, resumen: dict, error: str | None) -> None:
    conexion.execute(
        """
        INSERT INTO resumen_changesets (fecha_desde, fecha_hasta, actualizado_en, resumen_json, error)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(fecha_desde, fecha_hasta) DO UPDATE SET
            actualizado_en = excluded.actualizado_en,
            resumen_json = excluded.resumen_json,
            error = excluded.error
        """,
        (fecha_desde, fecha_hasta, ahora_utc(), json.dumps(resumen, ensure_ascii=True), error),
    )
    conexion.commit()


def resumen_para_reporte(conexion, config: Config, fecha_desde: str, fecha_hasta: str) -> dict:
    """Return a cached summary, refreshing with read-only OSM calls when stale."""
    fila = leer_cache(conexion, fecha_desde, fecha_hasta)
    cache = None
    if fila is not None:
        try:
            cache = json.loads(fila["resumen_json"])
        except json.JSONDecodeError:
            cache = None
        if cache is not None and _cache_vigente(fila["actualizado_en"]):
            return {
                "resumen": cache,
                "actualizado_en": fila["actualizado_en"],
                "desde_cache": True,
                "aviso": fila["error"],
            }
    try:
        resumen = descargar_resumen(config, fecha_desde, fecha_hasta)
        guardar_cache(conexion, fecha_desde, fecha_hasta, resumen, None)
        return {
            "resumen": resumen,
            "actualizado_en": ahora_utc(),
            "desde_cache": False,
            "aviso": None,
        }
    except (httpx.HTTPError, RuntimeError, ValueError, TypeError, json.JSONDecodeError):
        log.warning("changeset_summary_refresh_failed")
        aviso = "No se pudo actualizar la descarga de changesets. Se muestra el último resumen guardado."
        if cache is None:
            aviso = "No se pudo descargar el resumen de changesets de OpenStreetMap."
            cache = _resumen_vacio()
            return {
                "resumen": cache,
                "actualizado_en": None,
                "desde_cache": False,
                "aviso": aviso,
            }
        # Keep the previous summary, stamp the attempt, and wait for the cache window.
        guardar_cache(conexion, fecha_desde, fecha_hasta, cache, aviso)
        return {
            "resumen": cache,
            "actualizado_en": ahora_utc(),
            "desde_cache": True,
            "aviso": aviso,
        }
