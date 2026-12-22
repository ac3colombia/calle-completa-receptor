"""Coordinator login, review, deletion, JOSM export, and audit."""

from __future__ import annotations

import io
import logging
import os
import secrets
import time
import zipfile
from pathlib import Path
from urllib.parse import urlencode

import httpx
import piexif
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeSerializer

from receptor.auditoria import registrar
from receptor.fotos import revocar_aceptaciones
from receptor.identidad import Identidad, consultar_osm
from receptor.limites import comprobar_limite_ip
from receptor.mapillary import crear_subidor, ejecutar_lote, foto_revisada, resumen_lote
from receptor.procesado import (
    ahora_utc,
    deshacer,
    estado_de,
    fecha_borrado,
    marcar,
    oculto,
)

log = logging.getLogger("receptor")
router = APIRouter()
SESION_COORD_SEGUNDOS = 8 * 3600
OAUTH_ESTADO_SEGUNDOS = 10 * 60
OAUTH_ESTADO_TOPE = 256
# Autoescape is on for HTML templates so client values cannot inject markup.
plantillas = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "plantillas"))
plantillas.env.autoescape = True


def _pagina(request: Request, nombre: str, contexto: dict):
    respuesta = plantillas.TemplateResponse(request, nombre, contexto)
    respuesta.headers["Content-Security-Policy"] = "default-src 'self'"
    return respuesta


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
    sesion = request.app.state.sesiones_coord.get(sesion_id)
    if sesion is None:
        return None
    if sesion.get("caduca", 0) < time.time():
        request.app.state.sesiones_coord.pop(sesion_id, None)
        return None
    return sesion


def exigir_csrf(sesion: dict, csrf: str | None) -> None:
    esperado = str(sesion.get("csrf") or "")
    recibido = str(csrf or "")
    if not esperado or not recibido or not secrets.compare_digest(esperado, recibido):
        raise HTTPException(status_code=403, detail="Falta el token anti-CSRF.")


def _oauth_creado(valor) -> float:
    if isinstance(valor, dict):
        try:
            return float(valor.get("creado") or 0)
        except (TypeError, ValueError):
            return 0.0
    try:
        return float(valor)
    except (TypeError, ValueError):
        return 0.0


def _oauth_destino(valor) -> str:
    if isinstance(valor, dict):
        destino = str(valor.get("destino") or "coordinacion")
        if destino in {"coordinacion", "estadisticas"}:
            return destino
    return "coordinacion"


def _purgar_oauth(estados: dict) -> None:
    ahora = time.time()
    vencidos = [
        clave
        for clave, valor in estados.items()
        if ahora - _oauth_creado(valor) > OAUTH_ESTADO_SEGUNDOS
    ]
    for clave in vencidos:
        estados.pop(clave, None)
    while len(estados) >= OAUTH_ESTADO_TOPE:
        mas_viejo = min(estados, key=lambda clave: _oauth_creado(estados[clave]))
        estados.pop(mas_viejo, None)


def autorizado_para_coordinar(config, osm_id: int) -> bool:
    # An empty COORDINADORES list stays closed unless COORDINACION_ABIERTA is true.
    if config.coordinacion_abierta:
        return True
    return osm_id in config.coordinadores


def exigir_coordinador(request: Request) -> dict:
    sesion = sesion_actual(request)
    if sesion is None:
        raise HTTPException(status_code=401, detail="Debe entrar como coordinador.")
    if not autorizado_para_coordinar(request.app.state.config, sesion["osm_id"]):
        raise HTTPException(status_code=403, detail="Esta cuenta no está en la lista de coordinadores.")
    return sesion


def _filtros(request: Request) -> dict:
    q = request.query_params
    def num(nombre):
        bruto = q.get(nombre)
        if bruto is None or bruto == "":
            return None
        return float(bruto)
    estado = q.get("estado") or None
    if estado not in {None, "pendiente", "procesado"}:
        estado = None
    return {
        "fecha_desde": q.get("fecha_desde") or None,
        "fecha_hasta": q.get("fecha_hasta") or None,
        "lat_min": num("lat_min"),
        "lat_max": num("lat_max"),
        "lon_min": num("lon_min"),
        "lon_max": num("lon_max"),
        "estado": estado,
    }


def _filtrar_estado(sql: str, args: list, filtros: dict) -> tuple[str, list]:
    # Holder requests stay out of every coordination surface until deletion.
    sql += " AND (motivo_procesado IS NULL OR motivo_procesado != 'solicitud_titular')"
    if filtros.get("estado") == "pendiente":
        sql += " AND procesado_en IS NULL"
    elif filtros.get("estado") == "procesado":
        sql += " AND procesado_en IS NOT NULL"
    return sql, args


def _consultar_fotos(conexion, filtros: dict):
    sql = "SELECT * FROM fotos WHERE 1=1"
    args: list = []
    if filtros["fecha_desde"]:
        sql += " AND fecha >= ?"
        args.append(filtros["fecha_desde"])
    if filtros["fecha_hasta"]:
        sql += " AND fecha <= ?"
        args.append(filtros["fecha_hasta"])
    if filtros["lat_min"] is not None:
        sql += " AND lat >= ?"
        args.append(filtros["lat_min"])
    if filtros["lat_max"] is not None:
        sql += " AND lat <= ?"
        args.append(filtros["lat_max"])
    if filtros["lon_min"] is not None:
        sql += " AND lon >= ?"
        args.append(filtros["lon_min"])
    if filtros["lon_max"] is not None:
        sql += " AND lon <= ?"
        args.append(filtros["lon_max"])
    sql, args = _filtrar_estado(sql, args, filtros)
    sql += " ORDER BY fecha DESC, id DESC"
    return conexion.execute(sql, args).fetchall()


def _consultar_audios(conexion, filtros: dict):
    sql = "SELECT * FROM audios WHERE 1=1"
    args: list = []
    if filtros["fecha_desde"]:
        sql += " AND fecha >= ?"
        args.append(filtros["fecha_desde"])
    if filtros["fecha_hasta"]:
        sql += " AND fecha <= ?"
        args.append(filtros["fecha_hasta"])
    if filtros["lat_min"] is not None:
        sql += " AND lat >= ?"
        args.append(filtros["lat_min"])
    if filtros["lat_max"] is not None:
        sql += " AND lat <= ?"
        args.append(filtros["lat_max"])
    if filtros["lon_min"] is not None:
        sql += " AND lon >= ?"
        args.append(filtros["lon_min"])
    if filtros["lon_max"] is not None:
        sql += " AND lon <= ?"
        args.append(filtros["lon_max"])
    sql, args = _filtrar_estado(sql, args, filtros)
    sql += " ORDER BY fecha DESC, id DESC"
    return conexion.execute(sql, args).fetchall()


def _consultar_trazas(conexion, filtros: dict):
    sql = "SELECT * FROM trazas WHERE 1=1"
    args: list = []
    if filtros["fecha_desde"]:
        sql += " AND fecha >= ?"
        args.append(filtros["fecha_desde"])
    if filtros["fecha_hasta"]:
        sql += " AND fecha <= ?"
        args.append(filtros["fecha_hasta"])
    # A trace matches a rectangle when its bounding box overlaps the filter.
    if filtros["lat_min"] is not None:
        sql += " AND lat_max >= ?"
        args.append(filtros["lat_min"])
    if filtros["lat_max"] is not None:
        sql += " AND lat_min <= ?"
        args.append(filtros["lat_max"])
    if filtros["lon_min"] is not None:
        sql += " AND lon_max >= ?"
        args.append(filtros["lon_min"])
    if filtros["lon_max"] is not None:
        sql += " AND lon_min <= ?"
        args.append(filtros["lon_max"])
    sql, args = _filtrar_estado(sql, args, filtros)
    sql += " ORDER BY fecha DESC, id DESC"
    return conexion.execute(sql, args).fetchall()


def _detalle_filtros(filtros: dict) -> str:
    partes = []
    for clave, valor in filtros.items():
        if valor is not None:
            partes.append(f"{clave}={valor}")
    return ",".join(partes)


def _dms(valor: float) -> tuple:
    valor = abs(valor)
    grados = int(valor)
    minutos_f = (valor - grados) * 60
    minutos = int(minutos_f)
    segundos = round((minutos_f - minutos) * 60 * 10000)
    return ((grados, 1), (minutos, 1), (segundos, 10000))


def jpeg_para_josm(ruta: str, lat: float, lon: float, direccion: float | None) -> bytes:
    with open(ruta, "rb") as fh:
        original = fh.read()
    gps = {
        piexif.GPSIFD.GPSLatitudeRef: "N" if lat >= 0 else "S",
        piexif.GPSIFD.GPSLatitude: _dms(lat),
        piexif.GPSIFD.GPSLongitudeRef: "E" if lon >= 0 else "W",
        piexif.GPSIFD.GPSLongitude: _dms(lon),
    }
    if direccion is not None:
        gps[piexif.GPSIFD.GPSImgDirectionRef] = "T"
        gps[piexif.GPSIFD.GPSImgDirection] = (int(round(direccion * 100)), 100)
    exif = {"GPS": gps}
    salida = io.BytesIO()
    piexif.insert(piexif.dump(exif), original, salida)
    return salida.getvalue()


@router.get("/coordinacion/ayuda")
def pagina_ayuda(request: Request):
    # Help has no stored personal data. A coordinator session is optional.
    sesion = sesion_actual(request)
    osm_id = None
    if sesion is not None and autorizado_para_coordinar(
        request.app.state.config, sesion["osm_id"]
    ):
        osm_id = int(sesion["osm_id"])
    return _pagina(
        request,
        "ayuda.html",
        {
            "osm_id": osm_id,
            "temporales_habilitado": request.app.state.config.temporales_habilitado,
        },
    )


@router.get("/coordinacion")
def pagina_coordinacion(request: Request):
    sesion = sesion_actual(request)
    if sesion is None:
        return _pagina(request, "entrar.html", {})
    if not autorizado_para_coordinar(request.app.state.config, sesion["osm_id"]):
        raise HTTPException(status_code=403, detail="Esta cuenta no está en la lista de coordinadores.")
    filtros = _filtros(request)
    filas = _consultar_fotos(request.app.state.db, filtros)
    filas_audio = _consultar_audios(request.app.state.db, filtros)
    filas_traza = _consultar_trazas(request.app.state.db, filtros)
    registrar(
        request.app.state.db,
        sesion["osm_id"],
        "listado",
        detalle=_detalle_filtros(filtros),
    )
    config = request.app.state.config
    fotos = [
        {
            "id": int(fila["id"]),
            "osm_id": int(fila["osm_id"]),
            "fecha": fila["fecha"],
            "lat": fila["lat"],
            "lon": fila["lon"],
            "estado": estado_de(fila),
            "fecha_borrado": fecha_borrado(fila, config),
            "puede_marcar": fila["procesado_en"] is None and fila["difuminado_ok"] is not None,
        }
        for fila in filas
    ]
    audios = [
        {
            "id": int(fila["id"]),
            "osm_id": int(fila["osm_id"]),
            "fecha": fila["fecha"],
            "lat": fila["lat"],
            "lon": fila["lon"],
            "tiene_archivo": bool(fila["ruta"]),
            "tiene_texto": bool(fila["texto"]),
            "estado": estado_de(fila),
            "fecha_borrado": fecha_borrado(fila, config),
            "puede_marcar": fila["procesado_en"] is None,
        }
        for fila in filas_audio
    ]
    trazas = [
        {
            "id": int(fila["id"]),
            "osm_id": int(fila["osm_id"]),
            "fecha": fila["fecha"],
            "puntos": int(fila["puntos"]),
            "lat_min": fila["lat_min"],
            "lat_max": fila["lat_max"],
            "lon_min": fila["lon_min"],
            "lon_max": fila["lon_max"],
            "estado": estado_de(fila),
            "fecha_borrado": fecha_borrado(fila, config),
        }
        for fila in filas_traza
    ]
    consulta = urlencode({k: v for k, v in filtros.items() if v is not None})
    lote = resumen_lote(request.app.state.db)
    return _pagina(
        request,
        "lista.html",
        {
            "osm_id": int(sesion["osm_id"]),
            "filtros": filtros,
            "fotos": fotos,
            "audios": audios,
            "trazas": trazas,
            "consulta": consulta,
            "csrf": sesion["csrf"],
            "mapillary_activa": config.mapillary_activa,
            "mapillary": lote,
            "temporales_habilitado": config.temporales_habilitado,
        },
    )


def iniciar_oauth(request: Request, destino: str) -> RedirectResponse:
    """Start OSM OAuth. The registered redirect URI stays /coordinacion/retorno."""
    comprobar_limite_ip(request)
    config = request.app.state.config
    if not config.osm_oauth_client_id or not config.osm_oauth_redirect_uri:
        raise HTTPException(status_code=503, detail="El ingreso con OpenStreetMap no está configurado.")
    if destino not in {"coordinacion", "estadisticas"}:
        destino = "coordinacion"
    estado = secrets.token_urlsafe(24)
    _purgar_oauth(request.app.state.oauth_estados)
    request.app.state.oauth_estados[estado] = {"creado": time.time(), "destino": destino}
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


@router.get("/coordinacion/entrar")
def entrar(request: Request) -> RedirectResponse:
    return iniciar_oauth(request, "coordinacion")


@router.get("/coordinacion/retorno")
def retorno(request: Request, code: str = "", state: str = "") -> RedirectResponse:
    comprobar_limite_ip(request)
    config = request.app.state.config
    conexion = request.app.state.db
    estados = request.app.state.oauth_estados
    guardado = estados.get(state) if state else None
    creado = _oauth_creado(guardado) if guardado is not None else None
    destino = _oauth_destino(guardado)
    if creado is None or time.time() - creado > OAUTH_ESTADO_SEGUNDOS:
        if state:
            estados.pop(state, None)
        registrar(conexion, None, "login_rechazado", detalle="estado")
        raise HTTPException(status_code=400, detail="El retorno de OpenStreetMap no es válido.")
    estados.pop(state, None)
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
    if destino == "estadisticas":
        # Any OSM account may see its own mapping statistics. No coordinator list.
        from receptor.estadisticas import abrir_sesion_estadisticas

        registrar(conexion, identidad.osm_id, "login_estadisticas")
        return abrir_sesion_estadisticas(request, identidad.osm_id)
    if not autorizado_para_coordinar(config, identidad.osm_id):
        registrar(conexion, identidad.osm_id, "login_rechazado", detalle="lista")
        raise HTTPException(status_code=403, detail="Esta cuenta no está en la lista de coordinadores.")
    sesion_id = secrets.token_urlsafe(24)
    # The OSM token is used only to look up identity and is not kept in the session.
    request.app.state.sesiones_coord[sesion_id] = {
        "osm_id": identidad.osm_id,
        "csrf": secrets.token_urlsafe(24),
        "caduca": time.time() + SESION_COORD_SEGUNDOS,
    }
    registrar(conexion, identidad.osm_id, "login_correcto")
    log.info("coordinator_login osm_id=%s", identidad.osm_id)
    respuesta_http = RedirectResponse("/coordinacion", status_code=302)
    respuesta_http.set_cookie(
        "sesion_coord",
        _serializador(request).dumps(sesion_id),
        httponly=True,
        samesite="lax",
        secure=config.cookie_coord_segura,
        max_age=SESION_COORD_SEGUNDOS,
    )
    return respuesta_http


@router.post("/coordinacion/salir")
def salir(request: Request, csrf: str | None = Form(None)) -> RedirectResponse:
    sesion = exigir_coordinador(request)
    exigir_csrf(sesion, csrf)
    cookie = request.cookies.get("sesion_coord")
    if cookie:
        try:
            sesion_id = _serializador(request).loads(cookie)
            request.app.state.sesiones_coord.pop(sesion_id, None)
        except (BadSignature, HTTPException):
            pass
    respuesta = RedirectResponse("/coordinacion", status_code=303)
    respuesta.delete_cookie("sesion_coord")
    return respuesta


@router.get("/coordinacion/fotos/{foto_id}")
def ver_foto(foto_id: int, request: Request):
    sesion = exigir_coordinador(request)
    fila = request.app.state.db.execute("SELECT * FROM fotos WHERE id = ?", (foto_id,)).fetchone()
    if fila is None or oculto(fila):
        raise HTTPException(status_code=404, detail="No se encontró esa foto.")
    registrar(request.app.state.db, sesion["osm_id"], "ver_foto", objetivo=str(foto_id))
    foto = {
        "id": int(fila["id"]),
        "osm_id": int(fila["osm_id"]),
        "fecha": fila["fecha"],
        "lat": fila["lat"],
        "lon": fila["lon"],
        "direccion_camara": fila["direccion_camara"],
        "tipo_pregunta": fila["tipo_pregunta"],
        "tipo_objeto": fila["tipo_objeto"],
        "id_objeto": fila["id_objeto"],
        "respuesta": fila["respuesta"],
        "regiones_difuminadas": int(fila["regiones_difuminadas"]),
        "estado": estado_de(fila),
        "fecha_borrado": fecha_borrado(fila, request.app.state.config),
        "difuminado_ok": fila["difuminado_ok"],
        "motivo_procesado": fila["motivo_procesado"],
        "tiene_imagen": bool(fila["ruta"] and os.path.isfile(fila["ruta"])),
        "publicada_en": fila["publicada_en"],
        "revisada_mapillary": foto_revisada(fila),
        "puede_deshacer": bool(fila["procesado_en"]) and fila["motivo_procesado"] == "uso_terminado",
    }
    return _pagina(
        request,
        "foto.html",
        {"osm_id": int(sesion["osm_id"]), "foto": foto, "csrf": sesion["csrf"]},
    )


@router.get("/coordinacion/fotos/{foto_id}/imagen")
def imagen_foto(foto_id: int, request: Request) -> FileResponse:
    sesion = exigir_coordinador(request)
    fila = request.app.state.db.execute(
        "SELECT ruta, motivo_procesado FROM fotos WHERE id = ?",
        (foto_id,),
    ).fetchone()
    if fila is None or oculto(fila) or not fila["ruta"] or not os.path.isfile(fila["ruta"]):
        raise HTTPException(status_code=404, detail="No se encontró esa foto.")
    registrar(request.app.state.db, sesion["osm_id"], "ver_imagen", objetivo=str(foto_id))
    return FileResponse(fila["ruta"], media_type="image/jpeg")


def _foto_visible(conexion, foto_id: int):
    fila = conexion.execute("SELECT * FROM fotos WHERE id = ?", (foto_id,)).fetchone()
    if fila is None or oculto(fila):
        raise HTTPException(status_code=404, detail="No se encontró esa foto.")
    return fila


def _audio_visible(conexion, audio_id: int):
    fila = conexion.execute("SELECT * FROM audios WHERE id = ?", (audio_id,)).fetchone()
    if fila is None or oculto(fila):
        raise HTTPException(status_code=404, detail="No se encontró ese audio.")
    return fila


@router.post("/coordinacion/fotos/{foto_id}/difuminado")
def responder_difuminado(
    foto_id: int,
    request: Request,
    csrf: str | None = Form(None),
    difuminado_ok: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador(request)
    exigir_csrf(sesion, csrf)
    if difuminado_ok not in {"si", "no"}:
        raise HTTPException(status_code=400, detail="Debe indicar si el difuminado quedó bien.")
    conexion = request.app.state.db
    fila = _foto_visible(conexion, foto_id)
    if fila["procesado_en"]:
        raise HTTPException(status_code=400, detail="Esa foto ya está procesada.")
    if difuminado_ok == "no":
        # A visible face or plate must not wait for the processed retention window.
        if fila["ruta"] and os.path.isfile(fila["ruta"]):
            os.remove(fila["ruta"])
        conexion.execute(
            "UPDATE fotos SET ruta = '', difuminado_ok = 0 WHERE id = ?",
            (foto_id,),
        )
        marcar(conexion, "fotos", foto_id, "difuminado_deficiente", sesion["osm_id"])
        conexion.commit()
        registrar(conexion, sesion["osm_id"], "difuminado_deficiente", objetivo=str(foto_id))
        return RedirectResponse(f"/coordinacion/fotos/{foto_id}", status_code=303)
    conexion.execute("UPDATE fotos SET difuminado_ok = 1 WHERE id = ?", (foto_id,))
    conexion.commit()
    return RedirectResponse(f"/coordinacion/fotos/{foto_id}", status_code=303)


@router.post("/coordinacion/fotos/{foto_id}/procesar")
def procesar_foto(
    foto_id: int,
    request: Request,
    csrf: str | None = Form(None),
    difuminado_ok: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador(request)
    exigir_csrf(sesion, csrf)
    conexion = request.app.state.db
    fila = _foto_visible(conexion, foto_id)
    if fila["procesado_en"]:
        raise HTTPException(status_code=400, detail="Esa foto ya está procesada.")
    respuesta = difuminado_ok
    if respuesta in {"si", "no"}:
        if respuesta == "no":
            return responder_difuminado(foto_id, request, csrf, "no")
        conexion.execute("UPDATE fotos SET difuminado_ok = 1 WHERE id = ?", (foto_id,))
        fila = _foto_visible(conexion, foto_id)
    if fila["difuminado_ok"] is None:
        raise HTTPException(status_code=400, detail="Debe indicar si el difuminado quedó bien.")
    if int(fila["difuminado_ok"]) != 1:
        raise HTTPException(status_code=400, detail="Una foto con difuminado deficiente ya está procesada.")
    marcar(conexion, "fotos", foto_id, "uso_terminado", sesion["osm_id"])
    conexion.commit()
    registrar(conexion, sesion["osm_id"], "marcar_procesado", objetivo=str(foto_id))
    return RedirectResponse(f"/coordinacion/fotos/{foto_id}", status_code=303)


@router.post("/coordinacion/fotos/{foto_id}/deshacer")
def deshacer_foto(
    foto_id: int,
    request: Request,
    csrf: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador(request)
    exigir_csrf(sesion, csrf)
    conexion = request.app.state.db
    fila = _foto_visible(conexion, foto_id)
    if not deshacer(conexion, "fotos", foto_id):
        raise HTTPException(status_code=400, detail="No se puede deshacer el procesado de esa foto.")
    conexion.commit()
    registrar(conexion, sesion["osm_id"], "deshacer_procesado", objetivo=str(foto_id))
    return RedirectResponse(f"/coordinacion/fotos/{foto_id}", status_code=303)


def _ids_formulario(valor) -> list[int]:
    if valor is None or valor == "":
        return []
    if isinstance(valor, (list, tuple)):
        return [int(item) for item in valor]
    return [int(valor)]


@router.post("/coordinacion/procesar-seleccion")
def procesar_seleccion(
    request: Request,
    csrf: str | None = Form(None),
    foto_ids: list[int] | int | None = Form(None),
    audio_ids: list[int] | int | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador(request)
    exigir_csrf(sesion, csrf)
    conexion = request.app.state.db
    for foto_id in _ids_formulario(foto_ids):
        fila = conexion.execute("SELECT * FROM fotos WHERE id = ?", (foto_id,)).fetchone()
        if fila is None or oculto(fila) or fila["procesado_en"]:
            continue
        if fila["difuminado_ok"] is None or int(fila["difuminado_ok"]) != 1:
            raise HTTPException(
                status_code=400,
                detail="Solo se pueden marcar fotos cuyo difuminado ya fue respondido.",
            )
        marcar(conexion, "fotos", int(foto_id), "uso_terminado", sesion["osm_id"])
        registrar(conexion, sesion["osm_id"], "marcar_procesado", objetivo=str(foto_id))
    for audio_id in _ids_formulario(audio_ids):
        fila = conexion.execute("SELECT * FROM audios WHERE id = ?", (audio_id,)).fetchone()
        if fila is None or oculto(fila) or fila["procesado_en"]:
            continue
        marcar(conexion, "audios", int(audio_id), "uso_terminado", sesion["osm_id"])
        registrar(conexion, sesion["osm_id"], "marcar_procesado", objetivo=str(audio_id))
    conexion.commit()
    return RedirectResponse("/coordinacion", status_code=303)


@router.post("/coordinacion/usuarios/procesar")
def procesar_usuario_coord(
    request: Request,
    osm_id: int = Form(...),
    confirmar: str | None = Form(None),
    csrf: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador(request)
    exigir_csrf(sesion, csrf)
    if confirmar != "si":
        raise HTTPException(
            status_code=400,
            detail="Debe confirmar que marca como procesado todo lo de este usuario.",
        )
    conexion = request.app.state.db
    cuando = ahora_utc()
    fotos = conexion.execute("SELECT id FROM fotos WHERE osm_id = ?", (osm_id,)).fetchall()
    audios = conexion.execute("SELECT id FROM audios WHERE osm_id = ?", (osm_id,)).fetchall()
    trazas = conexion.execute("SELECT id FROM trazas WHERE osm_id = ?", (osm_id,)).fetchall()
    for fila in fotos:
        marcar(conexion, "fotos", int(fila["id"]), "solicitud_titular", sesion["osm_id"], cuando)
        registrar(conexion, sesion["osm_id"], "solicitud_titular", objetivo=str(int(fila["id"])))
    for fila in audios:
        marcar(conexion, "audios", int(fila["id"]), "solicitud_titular", sesion["osm_id"], cuando)
        registrar(conexion, sesion["osm_id"], "solicitud_titular", objetivo=str(int(fila["id"])))
    for fila in trazas:
        marcar(conexion, "trazas", int(fila["id"]), "solicitud_titular", sesion["osm_id"], cuando)
        registrar(conexion, sesion["osm_id"], "solicitud_titular", objetivo=str(int(fila["id"])))
    revocar_aceptaciones(conexion, osm_id)
    conexion.commit()
    return RedirectResponse("/coordinacion", status_code=303)


@router.post("/coordinacion/mapillary")
def subir_lote_mapillary(
    request: Request,
    csrf: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador(request)
    exigir_csrf(sesion, csrf)
    config = request.app.state.config
    if not config.mapillary_activa:
        raise HTTPException(
            status_code=503,
            detail="La subida a Mapillary está apagada hasta configurar las variables del servidor.",
        )
    subidor = getattr(request.app.state, "subidor_mapillary", None) or crear_subidor(config)
    # The button uploads the current reviewed batch without waiting for Sunday.
    resultado = ejecutar_lote(
        config,
        request.app.state.db,
        subidor,
        exigir_domingo=False,
    )
    registrar(
        request.app.state.db,
        sesion["osm_id"],
        "subir_mapillary",
        detalle=f"subidas={resultado['subidas']},fallidas={resultado['fallidas']}",
    )
    return RedirectResponse("/coordinacion", status_code=303)


@router.get("/coordinacion/josm.zip")
def exportar_josm(request: Request) -> Response:
    sesion = exigir_coordinador(request)
    filtros = _filtros(request)
    filas = _consultar_fotos(request.app.state.db, filtros)
    registrar(
        request.app.state.db,
        sesion["osm_id"],
        "exportar_josm",
        detalle=_detalle_filtros(filtros),
    )
    buffer = io.BytesIO()
    lineas = []
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fila in filas:
            if not os.path.isfile(fila["ruta"]):
                continue
            nombre = f"foto-{int(fila['id'])}.jpg"
            zf.writestr(
                nombre,
                jpeg_para_josm(fila["ruta"], float(fila["lat"]), float(fila["lon"]), fila["direccion_camara"]),
            )
            lineas.append(
                " | ".join(
                    [
                        f"id={int(fila['id'])}",
                        f"osm_id={int(fila['osm_id'])}",
                        f"archivo={nombre}",
                        f"lat={fila['lat']}",
                        f"lon={fila['lon']}",
                        f"direccion_camara={fila['direccion_camara']}",
                        f"fecha={fila['fecha']}",
                        f"tipo_pregunta={fila['tipo_pregunta']}",
                        f"tipo_objeto={fila['tipo_objeto']}",
                        f"id_objeto={fila['id_objeto']}",
                        f"respuesta={fila['respuesta']}",
                        f"regiones_difuminadas={int(fila['regiones_difuminadas'])}",
                    ]
                )
            )
        zf.writestr("fotos.txt", "\n".join(lineas) + ("\n" if lineas else ""))
        lineas_audio = []
        for fila in _consultar_audios(request.app.state.db, filtros):
            lineas_audio.append(
                " | ".join(
                    [
                        f"id={int(fila['id'])}",
                        f"osm_id={int(fila['osm_id'])}",
                        f"lat={fila['lat']}",
                        f"lon={fila['lon']}",
                        f"fecha={fila['fecha']}",
                        f"tipo_objeto={fila['tipo_objeto']}",
                        f"id_objeto={fila['id_objeto']}",
                        f"texto={fila['texto'] or ''}",
                    ]
                )
            )
        zf.writestr("audios.txt", "\n".join(lineas_audio) + ("\n" if lineas_audio else ""))
    return Response(
        buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=josm.zip"},
    )


@router.get("/coordinacion/audios/{audio_id}")
def ver_audio(audio_id: int, request: Request):
    sesion = exigir_coordinador(request)
    fila = request.app.state.db.execute("SELECT * FROM audios WHERE id = ?", (audio_id,)).fetchone()
    if fila is None or oculto(fila):
        raise HTTPException(status_code=404, detail="No se encontró ese audio.")
    registrar(request.app.state.db, sesion["osm_id"], "ver_audio", objetivo=str(audio_id))
    audio = {
        "id": int(fila["id"]),
        "osm_id": int(fila["osm_id"]),
        "fecha": fila["fecha"],
        "lat": fila["lat"],
        "lon": fila["lon"],
        "tipo_objeto": fila["tipo_objeto"],
        "id_objeto": fila["id_objeto"],
        "formato": fila["formato"],
        "duracion_segundos": fila["duracion_segundos"],
        "texto": fila["texto"],
        "tiene_archivo": bool(fila["ruta"] and os.path.isfile(fila["ruta"])),
        "estado": estado_de(fila),
        "fecha_borrado": fecha_borrado(fila, request.app.state.config),
        "motivo_procesado": fila["motivo_procesado"],
        "puede_deshacer": bool(fila["procesado_en"]) and fila["motivo_procesado"] == "uso_terminado",
    }
    return _pagina(
        request,
        "audio.html",
        {"osm_id": int(sesion["osm_id"]), "audio": audio, "csrf": sesion["csrf"]},
    )


@router.get("/coordinacion/audios/{audio_id}/archivo")
def archivo_audio(audio_id: int, request: Request) -> FileResponse:
    sesion = exigir_coordinador(request)
    fila = request.app.state.db.execute(
        "SELECT ruta, formato, motivo_procesado FROM audios WHERE id = ?",
        (audio_id,),
    ).fetchone()
    if fila is None or oculto(fila) or not fila["ruta"] or not os.path.isfile(fila["ruta"]):
        raise HTTPException(status_code=404, detail="No se encontró ese audio.")
    registrar(request.app.state.db, sesion["osm_id"], "reproducir_audio", objetivo=str(audio_id))
    tipo = "audio/ogg" if fila["formato"] == "ogg" else "audio/mp4"
    return FileResponse(fila["ruta"], media_type=tipo)


@router.post("/coordinacion/audios/{audio_id}/procesar")
def procesar_audio(
    audio_id: int,
    request: Request,
    csrf: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador(request)
    exigir_csrf(sesion, csrf)
    conexion = request.app.state.db
    fila = _audio_visible(conexion, audio_id)
    if fila["procesado_en"]:
        raise HTTPException(status_code=400, detail="Ese audio ya está procesado.")
    marcar(conexion, "audios", audio_id, "uso_terminado", sesion["osm_id"])
    conexion.commit()
    registrar(conexion, sesion["osm_id"], "marcar_procesado", objetivo=str(audio_id))
    return RedirectResponse(f"/coordinacion/audios/{audio_id}", status_code=303)


@router.post("/coordinacion/audios/{audio_id}/deshacer")
def deshacer_audio(
    audio_id: int,
    request: Request,
    csrf: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador(request)
    exigir_csrf(sesion, csrf)
    conexion = request.app.state.db
    _audio_visible(conexion, audio_id)
    if not deshacer(conexion, "audios", audio_id):
        raise HTTPException(status_code=400, detail="No se puede deshacer el procesado de ese audio.")
    conexion.commit()
    registrar(conexion, sesion["osm_id"], "deshacer_procesado", objetivo=str(audio_id))
    return RedirectResponse(f"/coordinacion/audios/{audio_id}", status_code=303)


def _traza_visible(conexion, traza_id: int):
    fila = conexion.execute("SELECT * FROM trazas WHERE id = ?", (traza_id,)).fetchone()
    if fila is None or oculto(fila):
        raise HTTPException(status_code=404, detail="No se encontró esa traza.")
    return fila


@router.get("/coordinacion/trazas/{traza_id}")
def ver_traza(traza_id: int, request: Request):
    sesion = exigir_coordinador(request)
    fila = request.app.state.db.execute("SELECT * FROM trazas WHERE id = ?", (traza_id,)).fetchone()
    if fila is None or oculto(fila):
        raise HTTPException(status_code=404, detail="No se encontró esa traza.")
    registrar(request.app.state.db, sesion["osm_id"], "ver_traza", objetivo=str(traza_id))
    traza = {
        "id": int(fila["id"]),
        "osm_id": int(fila["osm_id"]),
        "fecha": fila["fecha"],
        "puntos": int(fila["puntos"]),
        "lat_min": fila["lat_min"],
        "lat_max": fila["lat_max"],
        "lon_min": fila["lon_min"],
        "lon_max": fila["lon_max"],
        "version_gpx": fila["version_gpx"],
        "tiene_archivo": bool(fila["ruta"] and os.path.isfile(fila["ruta"])),
        "estado": estado_de(fila),
        "fecha_borrado": fecha_borrado(fila, request.app.state.config),
        "motivo_procesado": fila["motivo_procesado"],
    }
    return _pagina(
        request,
        "traza.html",
        {"osm_id": int(sesion["osm_id"]), "traza": traza, "csrf": sesion["csrf"]},
    )


@router.get("/coordinacion/trazas/{traza_id}/archivo")
def archivo_traza(traza_id: int, request: Request) -> FileResponse:
    sesion = exigir_coordinador(request)
    fila = request.app.state.db.execute(
        "SELECT ruta, motivo_procesado FROM trazas WHERE id = ?",
        (traza_id,),
    ).fetchone()
    if fila is None or oculto(fila) or not fila["ruta"] or not os.path.isfile(fila["ruta"]):
        raise HTTPException(status_code=404, detail="No se encontró esa traza.")
    registrar(request.app.state.db, sesion["osm_id"], "descargar_traza", objetivo=str(traza_id))
    return FileResponse(
        fila["ruta"],
        media_type="application/gpx+xml",
        filename=f"traza-{traza_id}.gpx",
    )
