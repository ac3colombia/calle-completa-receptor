"""Emergency temporary points: receive, review, public GeoJSON, and photos.

This module never writes to OpenStreetMap. The only OSM call is the existing
identity lookup used by the rest of the API.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from receptor.auditoria import registrar
from receptor.coordinacion import autorizado_para_coordinar, exigir_csrf, sesion_actual
from receptor.difuminar import ErrorDifuminado, difuminar
from receptor.fotos import (
    JPEG_MAGIA,
    _borrar_arbol,
    _exigir_aceptacion,
    _fecha_iso8601,
    _quitar_metadatos,
    _tiene_control,
    _verdadero,
)
from receptor.identidad import Identidad
from receptor.limites import (
    BOGOTA,
    _fecha_bogota,
    comprobar_limite_ip,
    comprobar_tope_disco,
    identidad_api,
)
from receptor.procesado import ahora_utc, borrar_archivo, iso_utc, parse_utc

log = logging.getLogger("receptor")
router = APIRouter()
plantillas = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "plantillas"))
plantillas.env.autoescape = True
_JS = (Path(__file__).resolve().parent / "plantillas" / "temporales.js").read_bytes()

CLAVE_EMERGENCIA = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
LARGO_MAX_NOTA = 200
LARGO_MAX_CLAVE = 64
LARGO_MAX_NOMBRE = 120
CACHE_SEGUNDOS = 60
AVISO_RETENCION_DIAS = 15
FUENTE_PUBLICA = "Calle Completa, AC3"
ESTADOS = frozenset({"pendiente", "publicado", "retirado"})


class CacheGeoJSON:
    """In-memory public GeoJSON, kept for 60 seconds unless a review invalidates it."""

    def __init__(self) -> None:
        self._datos: dict[str, tuple[float, bytes]] = {}

    def obtener(self, clave: str) -> bytes | None:
        item = self._datos.get(clave)
        if item is None:
            return None
        caduca, cuerpo = item
        if caduca < time.monotonic():
            self._datos.pop(clave, None)
            return None
        return cuerpo

    def guardar(self, clave: str, cuerpo: bytes) -> None:
        self._datos[clave] = (time.monotonic() + CACHE_SEGUNDOS, cuerpo)

    def invalidar(self, clave: str | None = None) -> None:
        if clave is None:
            self._datos.clear()
            return
        self._datos.pop(clave, None)


def cache_de(request: Request) -> CacheGeoJSON:
    cache = getattr(request.app.state, "cache_geojson_temporales", None)
    if cache is None:
        cache = CacheGeoJSON()
        request.app.state.cache_geojson_temporales = cache
    return cache


def exigir_modulo(request: Request) -> None:
    if not request.app.state.config.temporales_habilitado:
        raise HTTPException(status_code=404, detail="No se encontró esa página.")


def puede_gestionar_temporales(config, osm_id: int) -> bool:
    """Empty COORDINADORES: any account that may open a coordination session.

    A non-empty list keeps the previous rule: only those ids, and
    COORDINACION_ABIERTA does not grant this permission.
    """
    if not config.coordinadores:
        return autorizado_para_coordinar(config, osm_id)
    return osm_id in config.coordinadores


def exigir_coordinador_temporales(request: Request) -> dict:
    """Allow temporales management for the current coordination session."""
    exigir_modulo(request)
    sesion = sesion_actual(request)
    if sesion is None:
        raise HTTPException(status_code=401, detail="Debe entrar como coordinador.")
    if not puede_gestionar_temporales(request.app.state.config, int(sesion["osm_id"])):
        raise HTTPException(
            status_code=403,
            detail="Esta cuenta no puede gestionar los puntos temporales de emergencia.",
        )
    return sesion


def _pagina(request: Request, nombre: str, contexto: dict):
    respuesta = plantillas.TemplateResponse(request, nombre, contexto)
    respuesta.headers["Content-Security-Policy"] = "default-src 'self'"
    return respuesta


def _cabeceras_publicas() -> dict[str, str]:
    return {
        "Access-Control-Allow-Origin": "*",
        "Cache-Control": "public, max-age=60",
        "X-Content-Type-Options": "nosniff",
    }


def emergencia_abierta(conexion):
    return conexion.execute(
        "SELECT * FROM emergencias WHERE cerrada_en IS NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()


def emergencia_por_clave(conexion, clave: str):
    return conexion.execute("SELECT * FROM emergencias WHERE clave = ?", (clave,)).fetchone()


def _claves_tipos(config) -> set[str]:
    return {clave for clave, _nombre in config.temporales_tipos}


def _validar_nota(nota: str | None) -> str | None:
    if nota is None:
        return None
    texto = nota.strip()
    if not texto:
        return None
    if len(texto) > LARGO_MAX_NOTA or _tiene_control(texto):
        raise HTTPException(status_code=400, detail="La nota no es válida.")
    return texto


def _validar_clave(clave: str) -> str:
    texto = (clave or "").strip()
    if (
        not texto
        or len(texto) > LARGO_MAX_CLAVE
        or not CLAVE_EMERGENCIA.fullmatch(texto)
    ):
        raise HTTPException(
            status_code=400,
            detail="La clave debe usar solo minúsculas, dígitos y guiones.",
        )
    return texto


def _validar_nombre(nombre: str) -> str:
    texto = (nombre or "").strip()
    if not texto or len(texto) > LARGO_MAX_NOMBRE or _tiene_control(texto):
        raise HTTPException(status_code=400, detail="El nombre de la emergencia no es válido.")
    return texto


def puede_enviar(config, osm_id: int) -> bool:
    if config.temporales_quien_envia == "permitidos":
        return osm_id in config.usuarios_permitidos
    return osm_id in config.coordinadores


def temporales_hoy(conexion, osm_id: int) -> int:
    hoy = datetime.now(BOGOTA).date()
    filas = conexion.execute(
        "SELECT guardado_en FROM temporales WHERE osm_id = ?",
        (osm_id,),
    ).fetchall()
    return sum(1 for fila in filas if _fecha_bogota(fila["guardado_en"]) == hoy)


def comprobar_tope_diario_temporales(conexion, config, osm_id: int) -> None:
    if temporales_hoy(conexion, osm_id) >= config.max_temporales_dia:
        raise HTTPException(
            status_code=429,
            detail="Alcanzó el tope de puntos temporales de hoy. Los puntos ya guardados se conservan.",
        )


def _fecha_publica(valor: str | None) -> str | None:
    if not valor:
        return None
    try:
        return parse_utc(valor).date().isoformat()
    except ValueError:
        return valor[:10]


def vencido(fila, ahora: datetime | None = None) -> bool:
    if fila["estado"] != "publicado" or not fila["caduca_en"]:
        return False
    momento = ahora or datetime.now(timezone.utc)
    return parse_utc(fila["caduca_en"]) < momento


def _dias_restantes_tope(fila, config, ahora: datetime) -> int:
    limite = parse_utc(fila["guardado_en"]) + timedelta(days=config.retencion_maxima_dias)
    return (limite.date() - ahora.date()).days


async def _guardar_foto(request: Request, identidad: Identidad, archivo: UploadFile, fecha: str) -> tuple[str, int]:
    config = request.app.state.config
    _exigir_aceptacion(request, identidad)
    contenido = await archivo.read()
    if not contenido:
        raise HTTPException(status_code=400, detail="El archivo debe ser un JPEG.")
    tope = config.max_foto_kb * 1024
    if len(contenido) > tope:
        raise HTTPException(status_code=413, detail="La foto supera el tamaño máximo permitido.")
    if not contenido.startswith(JPEG_MAGIA):
        raise HTTPException(status_code=400, detail="El archivo debe ser un JPEG.")
    comprobar_tope_disco(config, len(contenido))
    trabajo = os.path.join(config.ruta_cuarentena, uuid.uuid4().hex)
    os.makedirs(trabajo, exist_ok=False)
    original = os.path.join(trabajo, "original.jpg")
    trabajo_limpio = os.path.join(trabajo, "trabajo.jpg")
    salida = os.path.join(trabajo, "difuminada.jpg")
    destino_final = None
    try:
        with open(original, "wb") as fh:
            fh.write(contenido)
        try:
            _quitar_metadatos(original, trabajo_limpio, fecha)
        except Exception:
            raise HTTPException(status_code=400, detail="El archivo debe ser un JPEG.")
        try:
            informe = difuminar(trabajo_limpio, salida)
            comprobar_tope_disco(config, os.path.getsize(salida))
        except HTTPException:
            raise
        except ErrorDifuminado:
            log.warning("temporary_blur_failed")
            raise HTTPException(
                status_code=500,
                detail="No se pudo difuminar la foto. No se guardó ningún archivo.",
            )
        nombre = f"{uuid.uuid4().hex}.jpg"
        destino_final = os.path.join(config.ruta_temporales, nombre)
        os.replace(salida, destino_final)
        return destino_final, int(informe["total"])
    except HTTPException:
        if destino_final and os.path.isfile(destino_final):
            _borrar_arbol(destino_final)
        raise
    except Exception:
        if destino_final and os.path.isfile(destino_final):
            _borrar_arbol(destino_final)
        log.warning("temporary_photo_failed")
        raise HTTPException(
            status_code=500,
            detail="No se pudo guardar la foto. No se conservó el original.",
        )
    finally:
        _borrar_arbol(trabajo)


async def guardar_punto(
    request: Request,
    identidad: Identidad,
    tipo: str,
    lat: float,
    lon: float,
    fecha_observacion: str,
    nota: str | None,
    foto: UploadFile | None,
    autoriza_guardar: str | None,
) -> dict:
    config = request.app.state.config
    if not puede_enviar(config, identidad.osm_id):
        raise HTTPException(
            status_code=403,
            detail="Este usuario no está autorizado a enviar puntos temporales.",
        )
    conexion = request.app.state.db
    emergencia = emergencia_abierta(conexion)
    if emergencia is None:
        raise HTTPException(
            status_code=409,
            detail="No hay una emergencia abierta. AC3 debe abrirla antes de recibir puntos.",
        )
    if tipo not in _claves_tipos(config):
        raise HTTPException(status_code=422, detail="El tipo no está en la lista permitida.")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(status_code=400, detail="La posición no es válida.")
    if not _fecha_iso8601(fecha_observacion):
        raise HTTPException(status_code=400, detail="La fecha debe estar en ISO 8601.")
    nota_limpia = _validar_nota(nota)
    hay_foto = foto is not None and bool(getattr(foto, "filename", None))
    if hay_foto and not _verdadero(autoriza_guardar):
        raise HTTPException(status_code=400, detail="Debe autorizar el guardado de la foto.")
    comprobar_tope_diario_temporales(conexion, config, identidad.osm_id)
    comprobar_tope_disco(config, 0)
    foto_ruta = None
    regiones = None
    try:
        if hay_foto:
            foto_ruta, regiones = await _guardar_foto(request, identidad, foto, fecha_observacion)
        id_publico = secrets.token_hex(16)
        conexion.execute(
            """
            INSERT INTO temporales (
                id_publico, emergencia_id, osm_id, tipo, lat, lon, fecha_observacion,
                nota, foto_ruta, regiones_difuminadas, difuminado_ok, estado, guardado_en
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pendiente', ?)
            """,
            (
                id_publico,
                int(emergencia["id"]),
                identidad.osm_id,
                tipo,
                lat,
                lon,
                fecha_observacion,
                nota_limpia,
                foto_ruta,
                regiones,
                None,
                ahora_utc(),
            ),
        )
        conexion.commit()
    except Exception:
        if foto_ruta:
            borrar_archivo(foto_ruta)
        raise
    log.info("temporary_saved")
    return {"id_publico": id_publico, "estado": "pendiente"}


def _punto_o_404(conexion, temporal_id: int):
    fila = conexion.execute("SELECT * FROM temporales WHERE id = ?", (temporal_id,)).fetchone()
    if fila is None:
        raise HTTPException(status_code=404, detail="No se encontró ese punto.")
    return fila


def _publicado_vigente(fila, ahora: datetime) -> bool:
    return fila["estado"] == "publicado" and not vencido(fila, ahora)


def _feature(fila, config, clave: str, base: str) -> dict:
    lat = float(fila["lat"])
    lon = float(fila["lon"])
    propiedades = {
        "id": fila["id_publico"],
        "tipo": fila["tipo"],
        "nombre_tipo": config.nombre_tipo_temporal(fila["tipo"]),
        "nota": fila["nota"] or "",
        "observado": _fecha_publica(fila["fecha_observacion"]),
        "verificado": _fecha_publica(fila["verificado_en"]),
        "caduca": _fecha_publica(fila["caduca_en"]),
    }
    if fila["tipo"] in config.temporales_tipos_posicion_aproximada:
        lat = round(lat, 3)
        lon = round(lon, 3)
        propiedades["posicion_aproximada"] = True
    if (
        config.temporales_publicar_fotos
        and fila["foto_ruta"]
        and fila["difuminado_ok"] is not None
        and int(fila["difuminado_ok"]) == 1
        and os.path.isfile(fila["foto_ruta"])
    ):
        propiedades["foto"] = f"{base.rstrip('/')}/temporales/{clave}/fotos/{fila['id_publico']}.jpg"
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": propiedades,
    }


def construir_geojson(conexion, config, emergencia, ahora: datetime, base: str, solo_publicados: bool = True) -> dict:
    if emergencia["cerrada_en"] and solo_publicados:
        return {
            "type": "FeatureCollection",
            "features": [],
            "emergencia": emergencia["nombre"],
            "generado": iso_utc(ahora),
            "fuente": FUENTE_PUBLICA,
            "cerrada": True,
        }
    filas = conexion.execute(
        """
        SELECT * FROM temporales
        WHERE emergencia_id = ? AND estado = 'publicado' AND caduca_en IS NOT NULL
        ORDER BY verificado_en DESC, id DESC
        """,
        (int(emergencia["id"]),),
    ).fetchall()
    features = []
    for fila in filas:
        if vencido(fila, ahora):
            continue
        features.append(_feature(fila, config, emergencia["clave"], base))
        if len(features) >= config.max_temporales_publicos:
            break
    cuerpo = {
        "type": "FeatureCollection",
        "features": features,
        "emergencia": emergencia["nombre"],
        "generado": iso_utc(ahora),
        "fuente": FUENTE_PUBLICA,
    }
    if emergencia["cerrada_en"]:
        cuerpo["cerrada"] = True
        cuerpo["features"] = []
    return cuerpo


def invalidar_geojson(request: Request, clave: str | None = None) -> None:
    cache_de(request).invalidar(clave)


def borrar_temporales_de_usuario(conexion, osm_id: int) -> int:
    filas = conexion.execute(
        "SELECT id, foto_ruta FROM temporales WHERE osm_id = ?",
        (osm_id,),
    ).fetchall()
    for fila in filas:
        borrar_archivo(fila["foto_ruta"])
    conexion.execute("DELETE FROM temporales WHERE osm_id = ?", (osm_id,))
    conexion.commit()
    return len(filas)


def borrar_punto(conexion, fila) -> None:
    borrar_archivo(fila["foto_ruta"] if "foto_ruta" in fila.keys() else None)
    conexion.execute("DELETE FROM temporales WHERE id = ?", (fila["id"],))


@router.post("/v1/temporales")
async def subir_temporal(
    request: Request,
    tipo: str = Form(...),
    lat: float = Form(...),
    lon: float = Form(...),
    fecha_observacion: str = Form(...),
    nota: str | None = Form(None),
    foto: UploadFile | None = File(None),
    autoriza_guardar: str | None = Form(None),
) -> JSONResponse:
    # Check the flag before identity so a disabled module is a plain 404.
    exigir_modulo(request)
    identidad = identidad_api(request)
    resultado = await guardar_punto(
        request, identidad, tipo, lat, lon, fecha_observacion, nota, foto, autoriza_guardar
    )
    return JSONResponse(resultado, status_code=201)


def _respuesta_geojson(cuerpo: bytes, status: int = 200) -> Response:
    return Response(
        content=cuerpo,
        status_code=status,
        media_type="application/geo+json",
        headers=_cabeceras_publicas(),
    )


@router.api_route("/temporales/{clave}.geojson", methods=["GET", "OPTIONS"])
def geojson_publico(clave: str, request: Request) -> Response:
    exigir_modulo(request)
    comprobar_limite_ip(request)
    if request.method == "OPTIONS":
        return Response(
            status_code=204,
            headers={
                **_cabeceras_publicas(),
                "Access-Control-Allow-Methods": "GET, OPTIONS",
                "Access-Control-Allow-Headers": "*",
            },
        )
    config = request.app.state.config
    conexion = request.app.state.db
    emergencia = emergencia_por_clave(conexion, clave)
    if emergencia is None:
        raise HTTPException(status_code=404, detail="No se encontró esa emergencia.")
    cache = cache_de(request)
    if not emergencia["cerrada_en"]:
        cached = cache.obtener(clave)
        if cached is not None:
            return _respuesta_geojson(cached)
    ahora = parse_utc(ahora_utc())
    cuerpo = construir_geojson(
        conexion, config, emergencia, ahora, str(request.base_url)
    )
    bruto = json.dumps(cuerpo, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if not emergencia["cerrada_en"]:
        cache.guardar(clave, bruto)
    return _respuesta_geojson(bruto)


@router.api_route("/temporales/{clave}/fotos/{id_publico}.jpg", methods=["GET", "OPTIONS"])
def foto_publica(clave: str, id_publico: str, request: Request) -> Response:
    exigir_modulo(request)
    config = request.app.state.config
    if not config.temporales_publicar_fotos:
        raise HTTPException(status_code=404, detail="No se encontró esa foto.")
    comprobar_limite_ip(request)
    if request.method == "OPTIONS":
        return Response(
            status_code=204,
            headers={
                **_cabeceras_publicas(),
                "Access-Control-Allow-Methods": "GET, OPTIONS",
                "Access-Control-Allow-Headers": "*",
            },
        )
    conexion = request.app.state.db
    emergencia = emergencia_por_clave(conexion, clave)
    if emergencia is None or emergencia["cerrada_en"]:
        raise HTTPException(status_code=404, detail="No se encontró esa foto.")
    fila = conexion.execute(
        "SELECT * FROM temporales WHERE id_publico = ? AND emergencia_id = ?",
        (id_publico, int(emergencia["id"])),
    ).fetchone()
    ahora = parse_utc(ahora_utc())
    if (
        fila is None
        or not _publicado_vigente(fila, ahora)
        or fila["difuminado_ok"] is None
        or int(fila["difuminado_ok"]) != 1
        or not fila["foto_ruta"]
        or not os.path.isfile(fila["foto_ruta"])
    ):
        raise HTTPException(status_code=404, detail="No se encontró esa foto.")
    respuesta = FileResponse(fila["foto_ruta"], media_type="image/jpeg")
    for clave_cab, valor in _cabeceras_publicas().items():
        respuesta.headers[clave_cab] = valor
    return respuesta


@router.get("/coordinacion/temporales.js")
def script_temporales(request: Request) -> Response:
    exigir_coordinador_temporales(request)
    respuesta = Response(content=_JS, media_type="text/javascript; charset=utf-8")
    respuesta.headers["Content-Security-Policy"] = "default-src 'self'"
    return respuesta


def _contexto_lista(request: Request, sesion: dict) -> dict:
    config = request.app.state.config
    conexion = request.app.state.db
    ahora = parse_utc(ahora_utc())
    abierta = emergencia_abierta(conexion)
    cerradas = conexion.execute(
        "SELECT * FROM emergencias WHERE cerrada_en IS NOT NULL ORDER BY cerrada_en DESC"
    ).fetchall()
    estado = request.query_params.get("estado") or None
    if estado not in {None, "pendiente", "publicado", "retirado", "vencido"}:
        estado = None
    tipo = request.query_params.get("tipo") or None
    if tipo and tipo not in _claves_tipos(config):
        tipo = None
    sql = "SELECT * FROM temporales WHERE 1=1"
    args: list = []
    if abierta is not None:
        sql += " AND emergencia_id = ?"
        args.append(int(abierta["id"]))
    elif cerradas:
        sql += " AND emergencia_id = ?"
        args.append(int(cerradas[0]["id"]))
    else:
        sql += " AND 0"
    if tipo:
        sql += " AND tipo = ?"
        args.append(tipo)
    sql += " ORDER BY guardado_en DESC, id DESC"
    puntos = []
    for fila in conexion.execute(sql, args).fetchall():
        estado_fila = fila["estado"]
        if vencido(fila, ahora):
            estado_fila = "vencido"
        if estado and estado_fila != estado:
            continue
        restantes = _dias_restantes_tope(fila, config, ahora)
        puntos.append(
            {
                "id": int(fila["id"]),
                "id_publico": fila["id_publico"],
                "osm_id": int(fila["osm_id"]),
                "tipo": fila["tipo"],
                "nombre_tipo": config.nombre_tipo_temporal(fila["tipo"]),
                "lat": fila["lat"],
                "lon": fila["lon"],
                "nota": fila["nota"] or "",
                "estado": estado_fila,
                "tiene_foto": bool(fila["foto_ruta"] and os.path.isfile(fila["foto_ruta"])),
                "aviso_retencion": restantes < AVISO_RETENCION_DIAS,
                "dias_restantes": restantes,
                "caduca": _fecha_publica(fila["caduca_en"]),
            }
        )
    fecha_borrado = None
    emergencia_vista = abierta or (cerradas[0] if cerradas else None)
    if emergencia_vista is not None and emergencia_vista["cerrada_en"]:
        fecha_borrado = iso_utc(
            parse_utc(emergencia_vista["cerrada_en"])
            + timedelta(days=config.temporales_dias_tras_cierre)
        )
    return {
        "osm_id": int(sesion["osm_id"]),
        "csrf": sesion["csrf"],
        "abierta": abierta,
        "emergencia": emergencia_vista,
        "fecha_borrado": fecha_borrado,
        "puntos": puntos,
        "filtro_estado": estado or "",
        "filtro_tipo": tipo or "",
        "tipos": config.temporales_tipos,
        "puede_abrir": abierta is None,
    }


@router.get("/coordinacion/temporales")
def pagina_temporales(request: Request):
    sesion = exigir_coordinador_temporales(request)
    registrar(request.app.state.db, sesion["osm_id"], "listado_temporales")
    return _pagina(request, "temporales.html", _contexto_lista(request, sesion))


@router.post("/coordinacion/temporales/abrir")
def abrir_emergencia(
    request: Request,
    csrf: str | None = Form(None),
    nombre: str = Form(...),
    clave: str = Form(...),
) -> RedirectResponse:
    sesion = exigir_coordinador_temporales(request)
    exigir_csrf(sesion, csrf)
    conexion = request.app.state.db
    if emergencia_abierta(conexion) is not None:
        raise HTTPException(status_code=409, detail="Ya hay una emergencia abierta.")
    clave_ok = _validar_clave(clave)
    nombre_ok = _validar_nombre(nombre)
    if emergencia_por_clave(conexion, clave_ok) is not None:
        raise HTTPException(status_code=409, detail="Esa clave de emergencia ya se usó.")
    conexion.execute(
        """
        INSERT INTO emergencias (clave, nombre, abierta_en, abierta_por)
        VALUES (?, ?, ?, ?)
        """,
        (clave_ok, nombre_ok, ahora_utc(), sesion["osm_id"]),
    )
    conexion.commit()
    registrar(conexion, sesion["osm_id"], "abrir_emergencia", objetivo=clave_ok)
    return RedirectResponse("/coordinacion/temporales", status_code=303)


@router.post("/coordinacion/temporales/cerrar")
def cerrar_emergencia(
    request: Request,
    csrf: str | None = Form(None),
    clave: str = Form(...),
) -> RedirectResponse:
    sesion = exigir_coordinador_temporales(request)
    exigir_csrf(sesion, csrf)
    conexion = request.app.state.db
    abierta = emergencia_abierta(conexion)
    if abierta is None:
        raise HTTPException(status_code=409, detail="No hay una emergencia abierta.")
    if (clave or "").strip() != abierta["clave"]:
        raise HTTPException(status_code=400, detail="Debe escribir la clave de la emergencia para cerrarla.")
    conexion.execute(
        "UPDATE emergencias SET cerrada_en = ?, cerrada_por = ? WHERE id = ?",
        (ahora_utc(), sesion["osm_id"], int(abierta["id"])),
    )
    conexion.commit()
    invalidar_geojson(request, abierta["clave"])
    registrar(conexion, sesion["osm_id"], "cerrar_emergencia", objetivo=abierta["clave"])
    return RedirectResponse("/coordinacion/temporales", status_code=303)


@router.post("/coordinacion/temporales/archivo")
def descargar_archivo(
    request: Request,
    csrf: str | None = Form(None),
) -> Response:
    sesion = exigir_coordinador_temporales(request)
    exigir_csrf(sesion, csrf)
    conexion = request.app.state.db
    emergencia = emergencia_abierta(conexion)
    if emergencia is None:
        emergencia = conexion.execute(
            "SELECT * FROM emergencias WHERE cerrada_en IS NOT NULL ORDER BY cerrada_en DESC LIMIT 1"
        ).fetchone()
    if emergencia is None:
        raise HTTPException(status_code=404, detail="No hay una emergencia para archivar.")
    ahora = parse_utc(ahora_utc())
    # Archive uses the same public fields. Closed emergencies still export published points until deletion.
    cuerpo = construir_geojson(
        conexion,
        request.app.state.config,
        {**dict(emergencia), "cerrada_en": None},
        ahora,
        str(request.base_url),
        solo_publicados=False,
    )
    if emergencia["cerrada_en"]:
        cuerpo["cerrada"] = True
    registrar(
        conexion,
        sesion["osm_id"],
        "descargar_archivo_emergencia",
        objetivo=emergencia["clave"],
    )
    bruto = json.dumps(cuerpo, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return Response(
        content=bruto,
        media_type="application/geo+json",
        headers={"Content-Disposition": f"attachment; filename={emergencia['clave']}.geojson"},
    )


@router.get("/coordinacion/temporales/nuevo")
def formulario_nuevo(request: Request):
    sesion = exigir_coordinador_temporales(request)
    abierta = emergencia_abierta(request.app.state.db)
    return _pagina(
        request,
        "temporales_nuevo.html",
        {
            "osm_id": int(sesion["osm_id"]),
            "csrf": sesion["csrf"],
            "tipos": request.app.state.config.temporales_tipos,
            "abierta": abierta,
        },
    )


@router.post("/coordinacion/temporales/nuevo")
async def enviar_formulario(
    request: Request,
    csrf: str | None = Form(None),
    tipo: str = Form(...),
    lat: float = Form(...),
    lon: float = Form(...),
    fecha_observacion: str = Form(...),
    nota: str | None = Form(None),
    foto: UploadFile | None = File(None),
    autoriza_guardar: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador_temporales(request)
    exigir_csrf(sesion, csrf)
    identidad = Identidad(osm_id=int(sesion["osm_id"]), osm_usuario="")
    await guardar_punto(
        request, identidad, tipo, lat, lon, fecha_observacion, nota, foto, autoriza_guardar
    )
    return RedirectResponse("/coordinacion/temporales", status_code=303)


@router.get("/coordinacion/temporales/{temporal_id}/imagen")
def imagen_temporal(temporal_id: int, request: Request) -> FileResponse:
    sesion = exigir_coordinador_temporales(request)
    fila = _punto_o_404(request.app.state.db, temporal_id)
    if not fila["foto_ruta"] or not os.path.isfile(fila["foto_ruta"]):
        raise HTTPException(status_code=404, detail="No se encontró esa foto.")
    registrar(request.app.state.db, sesion["osm_id"], "ver_foto_temporal", objetivo=str(temporal_id))
    return FileResponse(fila["foto_ruta"], media_type="image/jpeg")


@router.post("/coordinacion/temporales/{temporal_id}/nota")
def corregir_nota(
    temporal_id: int,
    request: Request,
    csrf: str | None = Form(None),
    nota: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador_temporales(request)
    exigir_csrf(sesion, csrf)
    conexion = request.app.state.db
    fila = _punto_o_404(conexion, temporal_id)
    if fila["estado"] != "pendiente":
        raise HTTPException(status_code=400, detail="La nota solo se corrige antes de publicar.")
    nota_limpia = _validar_nota(nota)
    conexion.execute("UPDATE temporales SET nota = ? WHERE id = ?", (nota_limpia, temporal_id))
    conexion.commit()
    # Record that the note changed. Do not store the previous text.
    registrar(conexion, sesion["osm_id"], "editar_nota_temporal", objetivo=str(temporal_id))
    return RedirectResponse("/coordinacion/temporales", status_code=303)


@router.post("/coordinacion/temporales/{temporal_id}/publicar")
def publicar_temporal(
    temporal_id: int,
    request: Request,
    csrf: str | None = Form(None),
    nota_sin_personas: str | None = Form(None),
    difuminado_ok: str | None = Form(None),
    no_es_albergue: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador_temporales(request)
    exigir_csrf(sesion, csrf)
    conexion = request.app.state.db
    fila = _punto_o_404(conexion, temporal_id)
    if fila["estado"] != "pendiente":
        raise HTTPException(status_code=400, detail="Solo se publica un punto pendiente.")
    if nota_sin_personas != "si":
        raise HTTPException(
            status_code=400,
            detail="Debe confirmar que la nota no menciona personas ni datos de contacto.",
        )
    tiene_foto = bool(fila["foto_ruta"] and os.path.isfile(fila["foto_ruta"]))
    if tiene_foto:
        if difuminado_ok not in {"si", "no"}:
            raise HTTPException(status_code=400, detail="Debe indicar si el difuminado quedó bien.")
        if difuminado_ok == "no":
            return _difuminado_no(request, sesion, fila)
        conexion.execute("UPDATE temporales SET difuminado_ok = 1 WHERE id = ?", (temporal_id,))
    if fila["tipo"] == "refugio_temporal" and no_es_albergue != "si":
        raise HTTPException(
            status_code=400,
            detail="Debe confirmar que no es un albergue de protección ni un lugar cuya ubicación deba reservarse.",
        )
    ahora = ahora_utc()
    caduca = iso_utc(parse_utc(ahora) + timedelta(days=request.app.state.config.temporales_dias_vigencia))
    conexion.execute(
        """
        UPDATE temporales
        SET estado = 'publicado', verificado_en = ?, verificado_por = ?, caduca_en = ?
        WHERE id = ?
        """,
        (ahora, sesion["osm_id"], caduca, temporal_id),
    )
    conexion.commit()
    emergencia = conexion.execute(
        "SELECT clave FROM emergencias WHERE id = ?", (fila["emergencia_id"],)
    ).fetchone()
    if emergencia:
        invalidar_geojson(request, emergencia["clave"])
    registrar(conexion, sesion["osm_id"], "publicar_temporal", objetivo=str(temporal_id))
    return RedirectResponse("/coordinacion/temporales", status_code=303)


def _difuminado_no(request: Request, sesion: dict, fila) -> RedirectResponse:
    conexion = request.app.state.db
    if fila["foto_ruta"] and os.path.isfile(fila["foto_ruta"]):
        os.remove(fila["foto_ruta"])
    conexion.execute(
        "UPDATE temporales SET foto_ruta = NULL, difuminado_ok = 0 WHERE id = ?",
        (int(fila["id"]),),
    )
    conexion.commit()
    emergencia = conexion.execute(
        "SELECT clave FROM emergencias WHERE id = ?", (fila["emergencia_id"],)
    ).fetchone()
    if emergencia:
        invalidar_geojson(request, emergencia["clave"])
    registrar(conexion, sesion["osm_id"], "difuminado_deficiente", objetivo=str(int(fila["id"])))
    return RedirectResponse("/coordinacion/temporales", status_code=303)


@router.post("/coordinacion/temporales/{temporal_id}/difuminado")
def responder_difuminado_temporal(
    temporal_id: int,
    request: Request,
    csrf: str | None = Form(None),
    difuminado_ok: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador_temporales(request)
    exigir_csrf(sesion, csrf)
    if difuminado_ok not in {"si", "no"}:
        raise HTTPException(status_code=400, detail="Debe indicar si el difuminado quedó bien.")
    fila = _punto_o_404(request.app.state.db, temporal_id)
    if difuminado_ok == "no":
        return _difuminado_no(request, sesion, fila)
    request.app.state.db.execute(
        "UPDATE temporales SET difuminado_ok = 1 WHERE id = ?",
        (temporal_id,),
    )
    request.app.state.db.commit()
    return RedirectResponse("/coordinacion/temporales", status_code=303)


@router.post("/coordinacion/temporales/{temporal_id}/verificar")
def verificar_temporal(
    temporal_id: int,
    request: Request,
    csrf: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador_temporales(request)
    exigir_csrf(sesion, csrf)
    conexion = request.app.state.db
    fila = _punto_o_404(conexion, temporal_id)
    if fila["estado"] != "publicado":
        raise HTTPException(status_code=400, detail="Solo se verifica un punto publicado.")
    ahora = ahora_utc()
    caduca = iso_utc(parse_utc(ahora) + timedelta(days=request.app.state.config.temporales_dias_vigencia))
    conexion.execute(
        """
        UPDATE temporales
        SET verificado_en = ?, verificado_por = ?, caduca_en = ?
        WHERE id = ?
        """,
        (ahora, sesion["osm_id"], caduca, temporal_id),
    )
    conexion.commit()
    emergencia = conexion.execute(
        "SELECT clave FROM emergencias WHERE id = ?", (fila["emergencia_id"],)
    ).fetchone()
    if emergencia:
        invalidar_geojson(request, emergencia["clave"])
    registrar(conexion, sesion["osm_id"], "verificar_temporal", objetivo=str(temporal_id))
    return RedirectResponse("/coordinacion/temporales", status_code=303)


@router.post("/coordinacion/temporales/{temporal_id}/retirar")
def retirar_temporal(
    temporal_id: int,
    request: Request,
    csrf: str | None = Form(None),
) -> RedirectResponse:
    sesion = exigir_coordinador_temporales(request)
    exigir_csrf(sesion, csrf)
    conexion = request.app.state.db
    fila = _punto_o_404(conexion, temporal_id)
    if fila["estado"] == "retirado":
        raise HTTPException(status_code=400, detail="Ese punto ya está retirado.")
    ahora = ahora_utc()
    conexion.execute(
        """
        UPDATE temporales
        SET estado = 'retirado', verificado_en = ?, verificado_por = ?
        WHERE id = ?
        """,
        (ahora, sesion["osm_id"], temporal_id),
    )
    conexion.commit()
    emergencia = conexion.execute(
        "SELECT clave FROM emergencias WHERE id = ?", (fila["emergencia_id"],)
    ).fetchone()
    if emergencia:
        invalidar_geojson(request, emergencia["clave"])
    registrar(conexion, sesion["osm_id"], "retirar_temporal", objetivo=str(temporal_id))
    return RedirectResponse("/coordinacion/temporales", status_code=303)
