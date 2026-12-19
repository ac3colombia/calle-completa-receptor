"""Coordinator login, review, deletion, JOSM export, and audit."""

from __future__ import annotations

import io
import logging
import os
import secrets
import zipfile
from urllib.parse import urlencode

import httpx
import piexif
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from itsdangerous import BadSignature, URLSafeSerializer

from receptor.auditoria import registrar
from receptor.fotos import borrar_fotos_de_usuario, revocar_aceptaciones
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


def _filtros(request: Request) -> dict:
    q = request.query_params
    def num(nombre):
        bruto = q.get(nombre)
        if bruto is None or bruto == "":
            return None
        return float(bruto)
    return {
        "fecha_desde": q.get("fecha_desde") or None,
        "fecha_hasta": q.get("fecha_hasta") or None,
        "lat_min": num("lat_min"),
        "lat_max": num("lat_max"),
        "lon_min": num("lon_min"),
        "lon_max": num("lon_max"),
    }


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
    filtros = _filtros(request)
    filas = _consultar_fotos(request.app.state.db, filtros)
    registrar(
        request.app.state.db,
        sesion["osm_id"],
        "listado",
        detalle=_detalle_filtros(filtros),
    )
    items = []
    for fila in filas:
        items.append(
            "<li>"
            f"Foto {int(fila['id'])} · id OSM {int(fila['osm_id'])} · "
            f"{fila['fecha']} · {fila['lat']}, {fila['lon']} · "
            f"<a href='/coordinacion/fotos/{int(fila['id'])}'>ver</a>"
            "</li>"
        )
    consulta = urlencode({k: v for k, v in filtros.items() if v is not None})
    html = f"""
    <!doctype html><html lang="es"><head><meta charset="utf-8"><title>Coordinación</title></head>
    <body>
    <h1>Coordinación</h1>
    <p>Id OSM: {int(sesion["osm_id"])}</p>
    <form method="get" action="/coordinacion">
      <label>Desde <input name="fecha_desde" value="{filtros['fecha_desde'] or ''}"></label>
      <label>Hasta <input name="fecha_hasta" value="{filtros['fecha_hasta'] or ''}"></label>
      <label>Lat mín <input name="lat_min" value="{'' if filtros['lat_min'] is None else filtros['lat_min']}"></label>
      <label>Lat máx <input name="lat_max" value="{'' if filtros['lat_max'] is None else filtros['lat_max']}"></label>
      <label>Lon mín <input name="lon_min" value="{'' if filtros['lon_min'] is None else filtros['lon_min']}"></label>
      <label>Lon máx <input name="lon_max" value="{'' if filtros['lon_max'] is None else filtros['lon_max']}"></label>
      <button type="submit">Filtrar</button>
    </form>
    <p><a href="/coordinacion/josm.zip?{consulta}">Descargar ZIP para JOSM</a></p>
    <ul>{''.join(items) or '<li>No hay fotos con ese filtro.</li>'}</ul>
    <form method="post" action="/coordinacion/usuarios/borrar">
      <label>Id OSM del usuario <input name="osm_id" required></label>
      <label><input type="checkbox" name="confirmar" value="si"> Confirmo el borrado de todas sus fotos y la revocación de sus aceptaciones</label>
      <button type="submit">Borrar datos del usuario</button>
    </form>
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


@router.get("/coordinacion/fotos/{foto_id}", response_class=HTMLResponse)
def ver_foto(foto_id: int, request: Request) -> HTMLResponse:
    sesion = exigir_coordinador(request)
    fila = request.app.state.db.execute("SELECT * FROM fotos WHERE id = ?", (foto_id,)).fetchone()
    if fila is None:
        raise HTTPException(status_code=404, detail="No se encontró esa foto.")
    registrar(request.app.state.db, sesion["osm_id"], "ver_foto", objetivo=str(foto_id))
    html = f"""
    <!doctype html><html lang="es"><head><meta charset="utf-8"><title>Foto {foto_id}</title></head>
    <body>
    <p>Id OSM del coordinador: {int(sesion["osm_id"])}</p>
    <p>Foto {int(fila["id"])} · id OSM {int(fila["osm_id"])}</p>
    <p>Fecha: {fila["fecha"]}</p>
    <p>Posición: {fila["lat"]}, {fila["lon"]}</p>
    <p>Dirección de cámara: {fila["direccion_camara"] if fila["direccion_camara"] is not None else "sin dato"}</p>
    <p>Pregunta: {fila["tipo_pregunta"]}</p>
    <p>Objeto: {fila["tipo_objeto"]} {fila["id_objeto"]}</p>
    <p>Respuesta: {fila["respuesta"]}</p>
    <p>Regiones difuminadas: {int(fila["regiones_difuminadas"])}</p>
    <p><img src="/coordinacion/fotos/{int(fila["id"])}/imagen" alt="Foto difuminada"></p>
    <form method="post" action="/coordinacion/fotos/{int(fila["id"])}/borrar">
      <button type="submit">Borrar esta foto</button>
    </form>
    <p><a href="/coordinacion">Volver</a></p>
    </body></html>
    """
    return HTMLResponse(html)


@router.get("/coordinacion/fotos/{foto_id}/imagen")
def imagen_foto(foto_id: int, request: Request) -> FileResponse:
    sesion = exigir_coordinador(request)
    fila = request.app.state.db.execute("SELECT ruta FROM fotos WHERE id = ?", (foto_id,)).fetchone()
    if fila is None or not os.path.isfile(fila["ruta"]):
        raise HTTPException(status_code=404, detail="No se encontró esa foto.")
    registrar(request.app.state.db, sesion["osm_id"], "ver_imagen", objetivo=str(foto_id))
    return FileResponse(fila["ruta"], media_type="image/jpeg")


@router.post("/coordinacion/fotos/{foto_id}/borrar")
def borrar_foto_coord(foto_id: int, request: Request) -> RedirectResponse:
    sesion = exigir_coordinador(request)
    conexion = request.app.state.db
    fila = conexion.execute("SELECT ruta FROM fotos WHERE id = ?", (foto_id,)).fetchone()
    if fila is None:
        raise HTTPException(status_code=404, detail="No se encontró esa foto.")
    if os.path.isfile(fila["ruta"]):
        os.remove(fila["ruta"])
    conexion.execute("DELETE FROM fotos WHERE id = ?", (foto_id,))
    conexion.commit()
    registrar(conexion, sesion["osm_id"], "borrar_foto", objetivo=str(foto_id))
    return RedirectResponse("/coordinacion", status_code=303)


@router.post("/coordinacion/usuarios/borrar")
def borrar_usuario_coord(
    request: Request,
    osm_id: int = Form(...),
    confirmar: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador(request)
    if confirmar != "si":
        raise HTTPException(status_code=400, detail="Debe confirmar el borrado de los datos del usuario.")
    conexion = request.app.state.db
    borrar_fotos_de_usuario(conexion, osm_id)
    revocar_aceptaciones(conexion, osm_id)
    registrar(conexion, sesion["osm_id"], "borrar_usuario", objetivo=str(osm_id))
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
    return Response(
        buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=josm.zip"},
    )
