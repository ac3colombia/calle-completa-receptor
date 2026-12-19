"""Coordinator login with OSM OAuth. The OSM token stays in process memory."""

from __future__ import annotations

import logging
import secrets
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from itsdangerous import BadSignature, URLSafeSerializer

from receptor.auditoria import registrar
from receptor.identidad import Identidad, consultar_osm
from receptor.limites import comprobar_limite_ip

log = logging.getLogger("receptor")
router = APIRouter()


def _serializador(request: Request) -> URLSafeSerializer:
    secreto = request.app.state.config.sesion_coord_secreto
    if not secreto:
        raise HTTPException(status_code=503, detail="La coordinación no está configurada.")
    return URLSafeSerializer(secreto, salt="coord-sesion")


def sesion_actual(request: Request) -> dict | None:
    cookie = request.cookies.get("sesion_coord")
    if not cookie:
        return None
    try:
        sesion_id = _serializador(request).loads(cookie)
    except (BadSignature, HTTPException):
        return None
    return request.app.state.sesiones_coord.get(sesion_id)


def exigir_coordinador(request: Request) -> dict:
    sesion = sesion_actual(request)
    if sesion is None:
        raise HTTPException(status_code=401, detail="Debe entrar como coordinador.")
    if sesion["osm_id"] not in request.app.state.config.coordinadores:
        raise HTTPException(status_code=403, detail="Esta cuenta no está en la lista de coordinadores.")
    return sesion


@router.get("/coordinacion", response_class=HTMLResponse)
def pagina_coordinacion(request: Request) -> HTMLResponse:
    sesion = sesion_actual(request)
    if sesion is None:
        html = """
        <!doctype html><html lang="es"><head><meta charset="utf-8"><title>Coordinación</title></head>
        <body>
        <h1>Coordinación</h1>
        <p><a href="/coordinacion/entrar">Entrar con OpenStreetMap</a></p>
        </body></html>
        """
        return HTMLResponse(html)
    registrar(request.app.state.db, sesion["osm_id"], "consulta_inicio")
    html = f"""
    <!doctype html><html lang="es"><head><meta charset="utf-8"><title>Coordinación</title></head>
    <body>
    <h1>Coordinación</h1>
    <p>Id OSM: {int(sesion["osm_id"])}</p>
    <p><a href="/coordinacion/salir">Salir</a></p>
    </body></html>
    """
    return HTMLResponse(html)


@router.get("/coordinacion/entrar")
def entrar(request: Request) -> RedirectResponse:
    comprobar_limite_ip(request)
    config = request.app.state.config
    if not config.osm_oauth_client_id or not config.osm_oauth_redirect_uri:
        raise HTTPException(status_code=503, detail="La coordinación no está configurada.")
    estado = secrets.token_urlsafe(24)
    request.app.state.oauth_estados.add(estado)
    consulta = urlencode(
        {
            "response_type": "code",
            "client_id": config.osm_oauth_client_id,
            "redirect_uri": config.osm_oauth_redirect_uri,
            "scope": "read_prefs",
            "state": estado,
        }
    )
    return RedirectResponse(f"{config.osm_oauth_base}/oauth2/authorize?{consulta}", status_code=302)


@router.get("/coordinacion/retorno")
def retorno(request: Request, code: str = "", state: str = "") -> RedirectResponse:
    comprobar_limite_ip(request)
    config = request.app.state.config
    conexion = request.app.state.db
    if not state or state not in request.app.state.oauth_estados:
        registrar(conexion, None, "login_rechazado", detalle="estado")
        raise HTTPException(status_code=400, detail="El retorno de OpenStreetMap no es válido.")
    request.app.state.oauth_estados.discard(state)
    try:
        respuesta = httpx.post(
            f"{config.osm_oauth_base}/oauth2/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": config.osm_oauth_redirect_uri,
                "client_id": config.osm_oauth_client_id,
                "client_secret": config.osm_oauth_client_secret,
            },
            headers={"User-Agent": config.user_agent, "Accept": "application/json"},
            timeout=10.0,
        )
    except httpx.HTTPError:
        registrar(conexion, None, "login_rechazado", detalle="oauth")
        raise HTTPException(status_code=503, detail="No se pudo completar el acceso con OpenStreetMap.")
    if respuesta.status_code != 200:
        registrar(conexion, None, "login_rechazado", detalle="oauth")
        raise HTTPException(status_code=401, detail="OpenStreetMap rechazó el acceso.")
    try:
        token = respuesta.json()["access_token"]
    except (ValueError, KeyError, TypeError):
        registrar(conexion, None, "login_rechazado", detalle="oauth")
        raise HTTPException(status_code=503, detail="No se pudo completar el acceso con OpenStreetMap.")
    try:
        identidad: Identidad = consultar_osm(config, token)
    except HTTPException:
        registrar(conexion, None, "login_rechazado", detalle="identidad")
        raise
    if identidad.osm_id not in config.coordinadores:
        registrar(conexion, identidad.osm_id, "login_rechazado", detalle="lista")
        raise HTTPException(status_code=403, detail="Esta cuenta no está en la lista de coordinadores.")
    sesion_id = secrets.token_urlsafe(24)
    request.app.state.sesiones_coord[sesion_id] = {
        "osm_id": identidad.osm_id,
        "token": token,
    }
    registrar(conexion, identidad.osm_id, "login_correcto")
    log.info("coordinator_login osm_id=%s", identidad.osm_id)
    respuesta_http = RedirectResponse("/coordinacion", status_code=302)
    respuesta_http.set_cookie(
        "sesion_coord",
        _serializador(request).dumps(sesion_id),
        httponly=True,
        samesite="lax",
    )
    return respuesta_http


@router.get("/coordinacion/salir")
def salir(request: Request) -> RedirectResponse:
    cookie = request.cookies.get("sesion_coord")
    if cookie:
        try:
            sesion_id = _serializador(request).loads(cookie)
            request.app.state.sesiones_coord.pop(sesion_id, None)
        except (BadSignature, HTTPException):
            pass
    respuesta = RedirectResponse("/coordinacion", status_code=302)
    respuesta.delete_cookie("sesion_coord")
    return respuesta
