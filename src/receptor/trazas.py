"""GPX trace upload: quarantine, validation, metadata stripping, and storage."""

from __future__ import annotations

import logging
import math
import os
import shutil
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile

from receptor.aceptaciones import aceptacion_vigente
from receptor.identidad import Identidad
from receptor.limites import comprobar_tope_diario_trazas, comprobar_tope_disco, identidad_api

log = logging.getLogger("receptor")
router = APIRouter()

GPX_NS_11 = "http://www.topografix.com/GPX/1/1"
GPX_NS_10 = "http://www.topografix.com/GPX/1/0"
VERSIONES = frozenset({"1.0", "1.1"})


def _ahora_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _verdadero(valor: str | None) -> bool:
    if valor is None:
        return False
    return valor.strip().lower() in {"1", "true", "verdadero", "si", "sí"}


def _tiene_control(valor: str) -> bool:
    return any(ord(caracter) < 32 or ord(caracter) == 127 for caracter in valor)


def _fecha_iso8601(valor: str) -> bool:
    if not valor or _tiene_control(valor):
        return False
    texto = valor[:-1] + "+00:00" if valor.endswith("Z") else valor
    try:
        datetime.fromisoformat(texto)
    except ValueError:
        return False
    return True


def _borrar_arbol(ruta: str | None) -> None:
    if not ruta:
        return
    if os.path.isdir(ruta):
        shutil.rmtree(ruta, ignore_errors=True)
    elif os.path.isfile(ruta):
        try:
            os.remove(ruta)
        except OSError:
            pass


def _exigir_aceptacion(request: Request, identidad: Identidad) -> None:
    config = request.app.state.config
    fila = aceptacion_vigente(request.app.state.db, identidad.osm_id, config.texto_aceptacion_version)
    if fila is None:
        raise HTTPException(
            status_code=403,
            detail="Hace falta una aceptación vigente y no revocada para guardar trazas.",
        )


def _local(tag: str) -> str:
    if tag.startswith("{"):
        return tag.rsplit("}", 1)[-1]
    return tag


def _hijos(elemento: ET.Element, nombre: str) -> list[ET.Element]:
    return [hijo for hijo in list(elemento) if _local(hijo.tag) == nombre]


def _primer_hijo(elemento: ET.Element, nombre: str) -> ET.Element | None:
    for hijo in list(elemento):
        if _local(hijo.tag) == nombre:
            return hijo
    return None


def _numero(valor: str | None) -> float | None:
    if valor is None:
        return None
    texto = valor.strip()
    if not texto or _tiene_control(texto):
        return None
    try:
        numero = float(texto)
    except ValueError:
        return None
    if not math.isfinite(numero):
        return None
    return numero


def _punto_valido(lat: float, lon: float) -> bool:
    return -90 <= lat <= 90 and -180 <= lon <= 180


def _texto_seguro(valor: str | None) -> str | None:
    if valor is None:
        return None
    texto = valor.strip()
    if not texto or _tiene_control(texto) or len(texto) > 40:
        return None
    return texto


def _leer_punto(elemento: ET.Element) -> dict | None:
    lat = _numero(elemento.get("lat"))
    lon = _numero(elemento.get("lon"))
    if lat is None or lon is None or not _punto_valido(lat, lon):
        return None
    ele_nodo = _primer_hijo(elemento, "ele")
    time_nodo = _primer_hijo(elemento, "time")
    ele = _numero(ele_nodo.text if ele_nodo is not None else None)
    tiempo = _texto_seguro(time_nodo.text if time_nodo is not None else None)
    if tiempo is not None and not _fecha_iso8601(tiempo):
        tiempo = None
    return {"lat": lat, "lon": lon, "ele": ele, "time": tiempo}


def _parece_gpx(contenido: bytes) -> str:
    if contenido.startswith(b"\xef\xbb\xbf"):
        contenido = contenido[3:]
    try:
        texto = contenido.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="El archivo debe ser un GPX válido.") from exc
    bajo = texto.lstrip().lower()
    if "<!doctype" in bajo or "<!entity" in bajo:
        raise HTTPException(status_code=400, detail="El archivo debe ser un GPX válido.")
    if "<gpx" not in bajo:
        raise HTTPException(status_code=400, detail="El archivo debe ser un GPX válido.")
    return texto


def validar_y_limpiar_gpx(contenido: bytes, tope_puntos: int) -> dict:
    """Parse GPX, require at least one track or route point, and rewrite a clean file."""
    texto = _parece_gpx(contenido)
    try:
        raiz = ET.fromstring(texto)
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail="El archivo debe ser un GPX válido.") from exc
    if _local(raiz.tag) != "gpx":
        raise HTTPException(status_code=400, detail="El archivo debe ser un GPX válido.")
    version = (raiz.get("version") or "").strip()
    if version not in VERSIONES:
        raise HTTPException(status_code=400, detail="El archivo debe ser un GPX válido.")

    pistas: list[list[list[dict]]] = []
    rutas: list[list[dict]] = []
    puntos = 0
    lat_min = lon_min = None
    lat_max = lon_max = None
    primera_fecha = None

    def _contar(punto: dict) -> None:
        nonlocal puntos, lat_min, lon_min, lat_max, lon_max, primera_fecha
        puntos += 1
        if puntos > tope_puntos:
            raise HTTPException(
                status_code=400,
                detail="La traza supera el número máximo de puntos permitido.",
            )
        lat_min = punto["lat"] if lat_min is None else min(lat_min, punto["lat"])
        lat_max = punto["lat"] if lat_max is None else max(lat_max, punto["lat"])
        lon_min = punto["lon"] if lon_min is None else min(lon_min, punto["lon"])
        lon_max = punto["lon"] if lon_max is None else max(lon_max, punto["lon"])
        if primera_fecha is None and punto["time"]:
            primera_fecha = punto["time"]

    for trk in _hijos(raiz, "trk"):
        segmentos: list[list[dict]] = []
        for trkseg in _hijos(trk, "trkseg"):
            segmento: list[dict] = []
            for trkpt in _hijos(trkseg, "trkpt"):
                punto = _leer_punto(trkpt)
                if punto is None:
                    raise HTTPException(
                        status_code=400,
                        detail="La traza GPX tiene un punto con posición no válida.",
                    )
                _contar(punto)
                segmento.append(punto)
            if segmento:
                segmentos.append(segmento)
        if segmentos:
            pistas.append(segmentos)

    for rte in _hijos(raiz, "rte"):
        ruta: list[dict] = []
        for rtept in _hijos(rte, "rtept"):
            punto = _leer_punto(rtept)
            if punto is None:
                raise HTTPException(
                    status_code=400,
                    detail="La traza GPX tiene un punto con posición no válida.",
                )
            _contar(punto)
            ruta.append(punto)
        if ruta:
            rutas.append(ruta)

    if puntos < 1:
        raise HTTPException(
            status_code=400,
            detail="El archivo GPX no contiene una traza.",
        )

    xmlns = GPX_NS_11 if version == "1.1" else GPX_NS_10
    lineas = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<gpx version="{escape(version)}" creator="CalleCompletaReceptor" xmlns="{xmlns}">',
    ]
    for segmentos in pistas:
        lineas.append("  <trk>")
        for segmento in segmentos:
            lineas.append("    <trkseg>")
            for punto in segmento:
                lineas.append(_xml_punto("trkpt", punto, "      "))
            lineas.append("    </trkseg>")
        lineas.append("  </trk>")
    for ruta in rutas:
        lineas.append("  <rte>")
        for punto in ruta:
            lineas.append(_xml_punto("rtept", punto, "    "))
        lineas.append("  </rte>")
    lineas.append("</gpx>")
    lineas.append("")
    limpio = "\n".join(lineas).encode("utf-8")
    fecha = None
    if primera_fecha:
        fecha = primera_fecha[:10] if len(primera_fecha) >= 10 else primera_fecha
    return {
        "contenido": limpio,
        "puntos": puntos,
        "lat_min": lat_min,
        "lat_max": lat_max,
        "lon_min": lon_min,
        "lon_max": lon_max,
        "fecha": fecha,
        "version": version,
    }


def _xml_punto(etiqueta: str, punto: dict, sangria: str) -> str:
    lat = f"{punto['lat']:.7f}".rstrip("0").rstrip(".")
    lon = f"{punto['lon']:.7f}".rstrip("0").rstrip(".")
    cuerpo = [f'{sangria}<{etiqueta} lat="{lat}" lon="{lon}">']
    if punto["ele"] is not None:
        cuerpo.append(f"{sangria}  <ele>{punto['ele']}</ele>")
    if punto["time"]:
        cuerpo.append(f"{sangria}  <time>{escape(punto['time'])}</time>")
    cuerpo.append(f"{sangria}</{etiqueta}>")
    return "\n".join(cuerpo)


@router.post("/v1/trazas")
async def subir_traza(
    request: Request,
    identidad: Identidad = Depends(identidad_api),
    archivo: UploadFile = File(...),
    autoriza_guardar: str | None = Form(None),
    fecha: str | None = Form(None),
) -> dict:
    config = request.app.state.config
    _exigir_aceptacion(request, identidad)
    if not _verdadero(autoriza_guardar):
        raise HTTPException(status_code=400, detail="Debe autorizar el guardado de la traza.")
    if fecha is not None and fecha.strip():
        if not _fecha_iso8601(fecha.strip()):
            raise HTTPException(status_code=400, detail="La fecha debe estar en ISO 8601.")
        fecha_form = fecha.strip()
    else:
        fecha_form = None

    contenido = await archivo.read()
    tope = config.max_traza_kb * 1024
    if len(contenido) > tope:
        raise HTTPException(status_code=413, detail="La traza supera el tamaño máximo permitido.")
    comprobar_tope_diario_trazas(request.app.state.db, config, identidad.osm_id)
    comprobar_tope_disco(config, len(contenido))

    trabajo = os.path.join(config.ruta_cuarentena, uuid.uuid4().hex)
    os.makedirs(trabajo, exist_ok=False)
    original = os.path.join(trabajo, "original.gpx")
    limpio = os.path.join(trabajo, "limpio.gpx")
    destino_final = None
    try:
        with open(original, "wb") as fh:
            fh.write(contenido)
        informe = validar_y_limpiar_gpx(contenido, config.max_traza_puntos)
        with open(limpio, "wb") as fh:
            fh.write(informe["contenido"])
        comprobar_tope_disco(config, os.path.getsize(limpio))
        nombre = f"{uuid.uuid4().hex}.gpx"
        destino_final = os.path.join(config.ruta_trazas, nombre)
        os.replace(limpio, destino_final)
        fecha_guardada = fecha_form or informe["fecha"] or _ahora_utc()[:10]
        conexion = request.app.state.db
        cursor = conexion.execute(
            """
            INSERT INTO trazas (
                osm_id, osm_usuario, ruta, puntos, lat_min, lat_max, lon_min, lon_max,
                fecha, version_gpx, guardado_en
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                identidad.osm_id,
                identidad.osm_usuario,
                destino_final,
                int(informe["puntos"]),
                informe["lat_min"],
                informe["lat_max"],
                informe["lon_min"],
                informe["lon_max"],
                fecha_guardada,
                informe["version"],
                _ahora_utc(),
            ),
        )
        conexion.commit()
        traza_id = int(cursor.lastrowid)
        log.info("trace_saved id=%s points=%s", traza_id, informe["puntos"])
        return {"id": traza_id}
    except HTTPException:
        if destino_final:
            _borrar_arbol(destino_final)
        raise
    except Exception:
        if destino_final:
            _borrar_arbol(destino_final)
        log.warning("trace_upload_failed")
        raise HTTPException(
            status_code=500,
            detail="No se pudo guardar la traza. No se conservó el original.",
        )
    finally:
        _borrar_arbol(trabajo)


def borrar_trazas_de_usuario(conexion, osm_id: int) -> int:
    filas = conexion.execute("SELECT id, ruta FROM trazas WHERE osm_id = ?", (osm_id,)).fetchall()
    for fila in filas:
        _borrar_arbol(fila["ruta"])
    conexion.execute("DELETE FROM trazas WHERE osm_id = ?", (osm_id,))
    conexion.commit()
    return len(filas)


@router.delete("/v1/trazas/{traza_id}")
def borrar_traza(
    traza_id: int,
    request: Request,
    identidad: Identidad = Depends(identidad_api),
) -> dict:
    conexion = request.app.state.db
    fila = conexion.execute(
        "SELECT id, osm_id, ruta FROM trazas WHERE id = ?",
        (traza_id,),
    ).fetchone()
    # Another user's trace is reported as missing so foreign ids are not revealed.
    if fila is None or int(fila["osm_id"]) != identidad.osm_id:
        raise HTTPException(status_code=404, detail="No se encontró esa traza.")
    _borrar_arbol(fila["ruta"])
    conexion.execute("DELETE FROM trazas WHERE id = ?", (traza_id,))
    conexion.commit()
    log.info("trace_deleted id=%s", traza_id)
    return {"borrada": True, "id": traza_id}
