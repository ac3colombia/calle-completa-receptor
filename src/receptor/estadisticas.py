"""Per-user Calle Completa mapping statistics from public OSM changesets.

Counts only changesets marked as Calle Completa. Reads the public OSM API with
GET, caches each user's matching changesets, and never writes to OpenStreetMap.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeSerializer

from receptor.changesets import (
    CACHE_SEGUNDOS,
    LIMITE_PAGINA,
    entero,
    es_changeset_calle_completa,
    osm_get,
    tags_de,
)
from receptor.config import Config
from receptor.coordinacion import iniciar_oauth, sesion_actual
from receptor.limites import comprobar_limite_ip, identidad_api
from receptor.paises import pais_de_changeset
from receptor.procesado import ahora_utc, parse_utc

log = logging.getLogger("receptor")
router = APIRouter()
plantillas = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "plantillas"))
plantillas.env.autoescape = True

# Walk one user's history, not the whole planet. 40 pages is 4000 changesets.
TOPE_PAGINAS_USUARIO = 40
# OSM history starts in 2005; `to` requires `from` on later pages.
ORIGEN_OSM = "2005-01-01T00:00:00Z"
ACTIVE_DATES_RANGE = 100
DIAS_SEMANA = 7
SESION_ESTADISTICAS_SEGUNDOS = 8 * 3600
FECHA_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
OSM_ID_RE = re.compile(r"^[1-9][0-9]{0,17}$")
CSP_ESTADISTICAS = "default-src 'self'"


class UsuarioOsmDesconocido(RuntimeError):
    """The public OSM API has no public user with that id."""


def _pagina(request: Request, nombre: str, contexto: dict):
    respuesta = plantillas.TemplateResponse(request, nombre, contexto)
    respuesta.headers["Content-Security-Policy"] = CSP_ESTADISTICAS
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    respuesta.headers["Referrer-Policy"] = "no-referrer"
    return respuesta


def _serializador(request: Request) -> URLSafeSerializer:
    secreto = request.app.state.config.sesion_coord_secreto
    if not secreto:
        raise HTTPException(status_code=503, detail="El ingreso con OpenStreetMap no está configurado.")
    return URLSafeSerializer(secreto, salt="estadisticas-sesion")


def sesion_estadisticas(request: Request) -> dict | None:
    cookie = request.cookies.get("sesion_estadisticas")
    if not cookie:
        return None
    try:
        sesion_id = _serializador(request).loads(cookie)
    except (BadSignature, HTTPException):
        return None
    sesion = request.app.state.sesiones_estadisticas.get(sesion_id)
    if sesion is None:
        return None
    if sesion.get("caduca", 0) < time.time():
        request.app.state.sesiones_estadisticas.pop(sesion_id, None)
        return None
    return sesion


def abrir_sesion_estadisticas(request: Request, osm_id: int) -> RedirectResponse:
    """Create a stats session after OSM login. The OSM token is not stored."""
    sesion_id = secrets.token_urlsafe(24)
    request.app.state.sesiones_estadisticas[sesion_id] = {
        "osm_id": int(osm_id),
        "csrf": secrets.token_urlsafe(24),
        "caduca": time.time() + SESION_ESTADISTICAS_SEGUNDOS,
    }
    log.info("statistics_login osm_id=%s", osm_id)
    respuesta = RedirectResponse("/estadisticas", status_code=302)
    respuesta.set_cookie(
        "sesion_estadisticas",
        _serializador(request).dumps(sesion_id),
        httponly=True,
        samesite="lax",
        secure=request.app.state.config.cookie_coord_segura,
        max_age=SESION_ESTADISTICAS_SEGUNDOS,
    )
    return respuesta


def osm_id_de_sesion(request: Request) -> tuple[int, str, str | None] | None:
    """Return osm id, session kind, and csrf when the person already logged in."""
    propia = sesion_estadisticas(request)
    if propia is not None:
        return int(propia["osm_id"]), "estadisticas", str(propia.get("csrf") or "")
    coordinacion = sesion_actual(request)
    if coordinacion is not None:
        return int(coordinacion["osm_id"]), "coordinacion", str(coordinacion.get("csrf") or "")
    return None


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


def _osm_id_valido(valor: str | None) -> int | None:
    if valor is None:
        return None
    texto = str(valor).strip()
    if not OSM_ID_RE.match(texto):
        return None
    return int(texto)


def _hoy_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_rango(params) -> dict:
    """Read optional desde, hasta, and dias. Empty values mean the full history."""
    dias_bruto = (params.get("dias") or "").strip()
    desde_bruto = (params.get("desde") or params.get("fecha_desde") or "").strip()
    hasta_bruto = (params.get("hasta") or params.get("fecha_hasta") or "").strip()
    if dias_bruto and (desde_bruto or hasta_bruto):
        raise HTTPException(
            status_code=400,
            detail="Use dias, o desde y hasta, no ambos.",
        )
    if dias_bruto:
        try:
            dias = int(dias_bruto)
        except ValueError:
            raise HTTPException(status_code=400, detail="dias debe ser un entero entre 1 y 3650.")
        if dias < 1 or dias > 3650:
            raise HTTPException(status_code=400, detail="dias debe ser un entero entre 1 y 3650.")
        hasta = _hoy_utc().date()
        desde = hasta - timedelta(days=dias - 1)
        return {
            "desde": desde.isoformat(),
            "hasta": hasta.isoformat(),
            "dias": dias,
        }
    desde = _fecha_valida(desde_bruto) if desde_bruto else None
    hasta = _fecha_valida(hasta_bruto) if hasta_bruto else None
    if desde_bruto and desde is None:
        raise HTTPException(status_code=400, detail="Las fechas deben estar en AAAA-MM-DD.")
    if hasta_bruto and hasta is None:
        raise HTTPException(status_code=400, detail="Las fechas deben estar en AAAA-MM-DD.")
    if desde and hasta and hasta < desde:
        raise HTTPException(status_code=400, detail="La fecha hasta no puede ser anterior a la fecha desde.")
    return {"desde": desde, "hasta": hasta, "dias": None}


def _en_rango(creado: str, desde: str | None, hasta: str | None) -> bool:
    dia = creado[:10] if len(creado) >= 10 else ""
    if not dia:
        return False
    if desde and dia < desde:
        return False
    if hasta and dia > hasta:
        return False
    return True


def _flotante(valor) -> float | None:
    try:
        return float(valor)
    except (TypeError, ValueError):
        return None


def _item_guardado(item: dict, tags: dict) -> dict:
    guardado = {
        "id": entero(item.get("id")),
        "created_at": str(item.get("created_at") or ""),
        "changes_count": entero(item.get("changes_count")),
        "created_count": entero(item.get("created_count")),
        "modified_count": entero(item.get("modified_count")),
        "deleted_count": entero(item.get("deleted_count")),
        "quest_type": str(tags.get("CalleCompleta:quest_type") or "").strip() or "sin_tipo",
    }
    for clave in ("min_lat", "min_lon", "max_lat", "max_lon"):
        numero = _flotante(item.get(clave))
        if numero is not None:
            guardado[clave] = numero
    pais = pais_de_changeset(guardado)
    if pais:
        guardado["country"] = pais
    return guardado


def _cache_vacio() -> dict:
    return {"changesets": [], "truncado": False}


def _listar_pagina_usuario(config: Config, osm_id: int, hasta_creado: str | None) -> list[dict]:
    params = {"user": str(osm_id), "limit": str(LIMITE_PAGINA)}
    if hasta_creado:
        # Later pages need `from` because OSM ignores `to` without it.
        params["from"] = ORIGEN_OSM
        params["to"] = hasta_creado
    respuesta = osm_get(config, "/api/0.6/changesets.json", params)
    if respuesta.status_code == 404:
        raise UsuarioOsmDesconocido("osm_user_not_found")
    if respuesta.status_code != 200:
        raise RuntimeError(f"changeset_list_status_{respuesta.status_code}")
    cuerpo = respuesta.json()
    items = cuerpo.get("changesets") or []
    if not isinstance(items, list):
        raise RuntimeError("changeset_list_bad_payload")
    return items


def descargar_historial(config: Config, osm_id: int) -> dict:
    """Fetch one user's public changesets and keep the Calle Completa ones."""
    vistos: set[int] = set()
    coincidencias: list[dict] = []
    hasta_creado = None
    truncado = False
    for pagina in range(TOPE_PAGINAS_USUARIO):
        items = _listar_pagina_usuario(config, osm_id, hasta_creado)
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
            tags = tags_de(item)
            if es_changeset_calle_completa(tags):
                coincidencias.append(_item_guardado(item, tags))
        if len(items) < LIMITE_PAGINA or nuevos == 0 or not mas_viejo:
            break
        hasta_creado = mas_viejo
        if pagina == TOPE_PAGINAS_USUARIO - 1:
            truncado = True
    coincidencias.sort(key=lambda fila: fila.get("created_at") or "")
    return {"changesets": coincidencias, "truncado": truncado}


def agregar(historial: dict, desde: str | None, hasta: str | None) -> dict:
    """Sum cached Calle Completa changesets. Quest types use changes_count, like a profile."""
    quest_types: dict[str, int] = {}
    semana_tipos: dict[str, int] = {}
    fechas: set[str] = set()
    fechas_recientes: set[str] = set()
    changesets = 0
    changes = 0
    created = 0
    modified = 0
    deleted = 0
    semana_changesets = 0
    semana_changes = 0
    primera = None
    ultima = None
    hoy = _hoy_utc().date()
    inicio_semana = (hoy - timedelta(days=DIAS_SEMANA - 1)).isoformat()
    inicio_recientes = (hoy - timedelta(days=ACTIVE_DATES_RANGE - 1)).isoformat()
    fin_hoy = hoy.isoformat()
    for item in historial.get("changesets") or []:
        creado = str(item.get("created_at") or "")
        if not _en_rango(creado, desde, hasta):
            continue
        changesets += 1
        cambios = entero(item.get("changes_count"))
        changes += cambios
        created += entero(item.get("created_count"))
        modified += entero(item.get("modified_count"))
        deleted += entero(item.get("deleted_count"))
        tipo = str(item.get("quest_type") or "sin_tipo")
        quest_types[tipo] = quest_types.get(tipo, 0) + cambios
        dia = creado[:10]
        fechas.add(dia)
        if primera is None or creado < primera:
            primera = creado
        if ultima is None or creado > ultima:
            ultima = creado
        if inicio_semana <= dia <= fin_hoy:
            semana_changesets += 1
            semana_changes += cambios
            semana_tipos[tipo] = semana_tipos.get(tipo, 0) + cambios
        if inicio_recientes <= dia <= fin_hoy:
            fechas_recientes.add(dia)
    return {
        "changesets": changesets,
        "changes": changes,
        "changes_count": changes,
        "created_count": created,
        "modified_count": modified,
        "deleted_count": deleted,
        "quest_types": quest_types,
        "days_active": len(fechas),
        "primera": primera,
        "ultima": ultima,
        "current_week_quest_types": semana_tipos,
        "current_week_changesets": semana_changesets,
        "current_week_changes": semana_changes,
        "active_dates": sorted(fechas_recientes),
        "truncado": bool(historial.get("truncado")),
    }


def _cache_vigente(actualizado_en: str) -> bool:
    try:
        edad = datetime.now(timezone.utc) - parse_utc(actualizado_en)
    except ValueError:
        return False
    return edad.total_seconds() < CACHE_SEGUNDOS


def leer_cache(conexion, osm_id: int):
    return conexion.execute(
        """
        SELECT actualizado_en, resumen_json, error
        FROM estadisticas_usuario
        WHERE osm_id = ?
        """,
        (osm_id,),
    ).fetchone()


def guardar_cache(conexion, osm_id: int, historial: dict, error: str | None) -> None:
    conexion.execute(
        """
        INSERT INTO estadisticas_usuario (osm_id, actualizado_en, resumen_json, error)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(osm_id) DO UPDATE SET
            actualizado_en = excluded.actualizado_en,
            resumen_json = excluded.resumen_json,
            error = excluded.error
        """,
        (osm_id, ahora_utc(), json.dumps(historial, ensure_ascii=True), error),
    )
    conexion.commit()


def historial_para_usuario(conexion, config: Config, osm_id: int) -> dict:
    """Return a cached user history, refreshing with read-only OSM calls when stale."""
    fila = leer_cache(conexion, osm_id)
    cache = None
    if fila is not None:
        try:
            cache = json.loads(fila["resumen_json"])
        except json.JSONDecodeError:
            cache = None
        if cache is not None and _cache_vigente(fila["actualizado_en"]):
            return {
                "historial": cache,
                "actualizado_en": fila["actualizado_en"],
                "desde_cache": True,
                "aviso": fila["error"],
            }
    try:
        historial = descargar_historial(config, osm_id)
        guardar_cache(conexion, osm_id, historial, None)
        return {
            "historial": historial,
            "actualizado_en": ahora_utc(),
            "desde_cache": False,
            "aviso": None,
        }
    except UsuarioOsmDesconocido:
        raise
    except (httpx.HTTPError, RuntimeError, ValueError, TypeError, json.JSONDecodeError):
        log.warning("user_statistics_refresh_failed osm_id=%s", osm_id)
        aviso = "No se pudo actualizar las estadísticas. Se muestra el último resumen guardado."
        if cache is None:
            aviso = "No se pudieron descargar las estadísticas de OpenStreetMap."
            return {
                "historial": _cache_vacio(),
                "actualizado_en": None,
                "desde_cache": False,
                "aviso": aviso,
            }
        guardar_cache(conexion, osm_id, cache, aviso)
        return {
            "historial": cache,
            "actualizado_en": ahora_utc(),
            "desde_cache": True,
            "aviso": aviso,
        }


def _fecha_iso_app(valor: str | None) -> str:
    """StreetComplete lastUpdate is ISO-8601 with offset, which the app parses as Instant."""
    if valor:
        try:
            momento = parse_utc(valor)
        except ValueError:
            momento = datetime.now(timezone.utc)
    else:
        momento = datetime.now(timezone.utc)
    return momento.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def _pais_de_item(item: dict) -> str | None:
    guardado = str(item.get("country") or "").strip()
    if guardado:
        return guardado.split("-", 1)[0]
    return pais_de_changeset(item)


def agregar_app(historial: dict) -> dict:
    """Build the StreetComplete statistics maps the Calle Completa parser requires."""
    quest_types: dict[str, int] = {}
    countries: dict[str, int] = {}
    semana_tipos: dict[str, int] = {}
    semana_paises: dict[str, int] = {}
    fechas: set[str] = set()
    fechas_recientes: set[str] = set()
    hoy = _hoy_utc().date()
    inicio_semana = (hoy - timedelta(days=DIAS_SEMANA - 1)).isoformat()
    inicio_recientes = (hoy - timedelta(days=ACTIVE_DATES_RANGE - 1)).isoformat()
    fin_hoy = hoy.isoformat()
    for item in historial.get("changesets") or []:
        creado = str(item.get("created_at") or "")
        if not _en_rango(creado, None, None):
            continue
        cambios = entero(item.get("changes_count"))
        tipo = str(item.get("quest_type") or "sin_tipo")
        quest_types[tipo] = quest_types.get(tipo, 0) + cambios
        pais = _pais_de_item(item)
        if pais:
            countries[pais] = countries.get(pais, 0) + cambios
        dia = creado[:10]
        fechas.add(dia)
        if inicio_semana <= dia <= fin_hoy:
            semana_tipos[tipo] = semana_tipos.get(tipo, 0) + cambios
            if pais:
                semana_paises[pais] = semana_paises.get(pais, 0) + cambios
        if inicio_recientes <= dia <= fin_hoy:
            fechas_recientes.add(dia)
    return {
        "questTypes": quest_types,
        "countries": countries,
        "daysActive": len(fechas),
        "currentWeekQuestTypes": semana_tipos,
        "currentWeekCountries": semana_paises,
        "activeDates": sorted(fechas_recientes),
    }


def armar_respuesta_app(consulta: dict) -> dict:
    """JSON shape of GET /statistics/?user_id= as parsed by Calle Completa."""
    agregado = agregar_app(consulta["historial"])
    sin_datos = consulta.get("actualizado_en") is None and bool(consulta.get("aviso"))
    return {
        "questTypes": agregado["questTypes"],
        "countries": agregado["countries"],
        "countryRanks": {},
        # No global ranking table: StreetComplete uses -1 when the user is unranked.
        "rank": -1,
        "currentWeekRank": -1,
        "currentWeekQuestTypes": agregado["currentWeekQuestTypes"],
        "currentWeekCountries": agregado["currentWeekCountries"],
        "currentWeekCountryRanks": {},
        "daysActive": agregado["daysActive"],
        "activeDatesRange": ACTIVE_DATES_RANGE,
        "activeDates": agregado["activeDates"],
        "lastUpdate": _fecha_iso_app(consulta.get("actualizado_en")),
        # If OSM failed and nothing is cached, keep the app from replacing local stats.
        "isAnalyzing": sin_datos,
    }


def armar_respuesta(osm_id: int, rango: dict, consulta: dict) -> dict:
    agregado = agregar(consulta["historial"], rango.get("desde"), rango.get("hasta"))
    quest_types = agregado["quest_types"]
    semana = agregado["current_week_quest_types"]
    return {
        "user_id": osm_id,
        "changesets": agregado["changesets"],
        "changes": agregado["changes"],
        "changes_count": agregado["changes_count"],
        "created_count": agregado["created_count"],
        "modified_count": agregado["modified_count"],
        "deleted_count": agregado["deleted_count"],
        "quest_types": quest_types,
        "questTypes": quest_types,
        "rango": {
            "desde": rango.get("desde"),
            "hasta": rango.get("hasta"),
            "dias": rango.get("dias"),
            "primera": agregado["primera"],
            "ultima": agregado["ultima"],
        },
        "days_active": agregado["days_active"],
        "daysActive": agregado["days_active"],
        "active_dates": agregado["active_dates"],
        "activeDates": agregado["active_dates"],
        "activeDatesRange": ACTIVE_DATES_RANGE,
        "current_week_quest_types": semana,
        "currentWeekQuestTypes": semana,
        "current_week_changesets": agregado["current_week_changesets"],
        "current_week_changes": agregado["current_week_changes"],
        "lastUpdate": consulta["actualizado_en"],
        "isAnalyzing": False,
        "truncado": agregado["truncado"],
        "desde_cache": consulta["desde_cache"],
        "aviso": consulta["aviso"],
    }


def _consulta_o_404(conexion, config: Config, osm_id: int) -> dict:
    try:
        return historial_para_usuario(conexion, config, osm_id)
    except UsuarioOsmDesconocido:
        raise HTTPException(
            status_code=404,
            detail="No hay un usuario público de OpenStreetMap con ese id.",
        )


def _json_estadisticas(request: Request, osm_id: int) -> JSONResponse:
    rango = parse_rango(request.query_params)
    consulta = _consulta_o_404(request.app.state.db, request.app.state.config, osm_id)
    return JSONResponse(armar_respuesta(osm_id, rango, consulta))


def _json_app(request: Request) -> JSONResponse:
    """Same query as the app: GET .../statistics/?user_id=<osm id>. Any User-Agent is accepted."""
    comprobar_limite_ip(request)
    osm_id = _osm_id_valido(request.query_params.get("user_id"))
    if osm_id is None:
        raise HTTPException(status_code=400, detail="Missing user_id parameter")
    consulta = _consulta_o_404(request.app.state.db, request.app.state.config, osm_id)
    return JSONResponse(armar_respuesta_app(consulta))


@router.get("/statistics/")
@router.get("/statistics")
def api_estadisticas_app(request: Request):
    return _json_app(request)


@router.get("/v1/estadisticas")
def api_estadisticas(request: Request):
    """Public JSON keyed by OSM user id. Optional desde, hasta, or dias."""
    comprobar_limite_ip(request)
    osm_id = _osm_id_valido(request.query_params.get("user_id") or request.query_params.get("osm_id"))
    if osm_id is None:
        raise HTTPException(status_code=400, detail="Falta user_id, el id numérico de OpenStreetMap.")
    return _json_estadisticas(request, osm_id)


@router.get("/v1/estadisticas/mia")
def api_estadisticas_mia(request: Request):
    """Token-authenticated JSON for the caller. Same counts as the public user_id API."""
    identidad = identidad_api(request)
    return _json_estadisticas(request, identidad.osm_id)


@router.get("/estadisticas")
def pagina_estadisticas(request: Request):
    comprobar_limite_ip(request)
    sesion = osm_id_de_sesion(request)
    if sesion is None:
        return _pagina(request, "estadisticas_entrar.html", {})
    osm_id, tipo, csrf = sesion
    aviso_rango = None
    rango = {"desde": None, "hasta": None, "dias": None}
    try:
        rango = parse_rango(request.query_params)
    except HTTPException as exc:
        aviso_rango = str(exc.detail)
    stats = None
    if aviso_rango is None:
        try:
            consulta = historial_para_usuario(
                request.app.state.db, request.app.state.config, osm_id
            )
            stats = armar_respuesta(osm_id, rango, consulta)
        except UsuarioOsmDesconocido:
            aviso_rango = "No hay un usuario público de OpenStreetMap con ese id."
    return _pagina(
        request,
        "estadisticas.html",
        {
            "osm_id": osm_id,
            "tipo_sesion": tipo,
            "csrf": csrf,
            "desde": rango.get("desde") or (request.query_params.get("desde") or ""),
            "hasta": rango.get("hasta") or (request.query_params.get("hasta") or ""),
            "dias": rango.get("dias") or (request.query_params.get("dias") or ""),
            "aviso_rango": aviso_rango,
            "stats": stats,
        },
    )


@router.get("/estadisticas/entrar")
def entrar_estadisticas(request: Request) -> RedirectResponse:
    return iniciar_oauth(request, "estadisticas")


@router.post("/estadisticas/salir")
def salir_estadisticas(request: Request, csrf: str | None = Form(None)) -> RedirectResponse:
    sesion = sesion_estadisticas(request)
    if sesion is None:
        return RedirectResponse("/estadisticas", status_code=303)
    esperado = str(sesion.get("csrf") or "")
    recibido = str(csrf or "")
    if not esperado or not recibido or not secrets.compare_digest(esperado, recibido):
        raise HTTPException(status_code=403, detail="Falta el token anti-CSRF.")
    cookie = request.cookies.get("sesion_estadisticas")
    if cookie:
        try:
            sesion_id = _serializador(request).loads(cookie)
            request.app.state.sesiones_estadisticas.pop(sesion_id, None)
        except (BadSignature, HTTPException):
            pass
    respuesta = RedirectResponse("/estadisticas", status_code=303)
    respuesta.delete_cookie("sesion_estadisticas")
    return respuesta
