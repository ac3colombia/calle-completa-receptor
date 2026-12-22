"""Photo upload: quarantine, metadata stripping, blur, and storage of the blurred JPEG."""

from __future__ import annotations

import logging
import os
import re
import shutil
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from PIL import Image

from receptor.aceptaciones import aceptacion_vigente
from receptor.audios import borrar_audios_de_usuario
from receptor.trazas import borrar_trazas_de_usuario
from receptor.difuminar import ErrorDifuminado, difuminar
from receptor.identidad import Identidad
from receptor.limites import comprobar_tope_diario, comprobar_tope_disco, identidad_api
from receptor.procesado import iso_utc, marcar, parse_utc

log = logging.getLogger("receptor")
router = APIRouter()

JPEG_MAGIA = b"\xff\xd8\xff"
TIPOS_OBJETO = frozenset({"node", "way", "relation"})
ID_OBJETO = re.compile(r"^[0-9]+$")
LARGO_MAX_TEXTO = 200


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


def _texto_campo(valor: str, nombre: str) -> None:
    if len(valor) > LARGO_MAX_TEXTO or _tiene_control(valor):
        raise HTTPException(
            status_code=400,
            detail=f"El campo {nombre} no es válido.",
        )


def validar_metadatos_foto(
    fecha: str,
    tipo_pregunta: str,
    tipo_objeto: str,
    id_objeto: str,
    respuesta: str,
) -> None:
    if not _fecha_iso8601(fecha):
        raise HTTPException(status_code=400, detail="La fecha debe estar en ISO 8601.")
    _texto_campo(tipo_pregunta, "tipo_pregunta")
    _texto_campo(respuesta, "respuesta")
    if tipo_objeto not in TIPOS_OBJETO:
        raise HTTPException(status_code=400, detail="El tipo de objeto debe ser node, way o relation.")
    if not ID_OBJETO.fullmatch(id_objeto):
        raise HTTPException(status_code=400, detail="El id de objeto debe contener solo dígitos.")


def _borrar_arbol(ruta: str) -> None:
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
            detail="Hace falta una aceptación vigente y no revocada para guardar fotos.",
        )


def _quitar_metadatos(origen: str, destino: str, fecha: str) -> None:
    """Drop EXIF and other metadata. Keep the capture date on the working file."""
    with Image.open(origen) as imagen:
        imagen = imagen.convert("RGB")
        exif = Image.Exif()
        # 36867 is DateTimeOriginal. Position and camera direction stay out of the file.
        exif[36867] = fecha
        imagen.save(destino, format="JPEG", quality=90, exif=exif)


@router.post("/v1/fotos")
async def subir_foto(
    request: Request,
    identidad: Identidad = Depends(identidad_api),
    archivo: UploadFile = File(...),
    lat: float = Form(...),
    lon: float = Form(...),
    fecha: str = Form(...),
    tipo_pregunta: str = Form(...),
    tipo_objeto: str = Form(...),
    id_objeto: str = Form(...),
    respuesta: str = Form(...),
    autoriza_guardar: str | None = Form(None),
    direccion_camara: float | None = Form(None),
) -> dict:
    config = request.app.state.config
    _exigir_aceptacion(request, identidad)
    if not _verdadero(autoriza_guardar):
        raise HTTPException(status_code=400, detail="Debe autorizar el guardado de la foto.")
    validar_metadatos_foto(fecha, tipo_pregunta, tipo_objeto, id_objeto, respuesta)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(status_code=400, detail="La posición no es válida.")
    if direccion_camara is not None and not (0 <= direccion_camara < 360):
        raise HTTPException(status_code=400, detail="La dirección de cámara no es válida.")

    contenido = await archivo.read()
    tope = config.max_foto_kb * 1024
    if len(contenido) > tope:
        raise HTTPException(status_code=413, detail="La foto supera el tamaño máximo permitido.")
    if not contenido.startswith(JPEG_MAGIA):
        raise HTTPException(status_code=400, detail="El archivo debe ser un JPEG.")
    comprobar_tope_diario(request.app.state.db, config, identidad.osm_id)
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
            log.warning("blur_failed")
            raise HTTPException(
                status_code=500,
                detail="No se pudo difuminar la foto. No se guardó ningún archivo.",
            )
        nombre = f"{uuid.uuid4().hex}.jpg"
        destino_final = os.path.join(config.ruta_fotos, nombre)
        os.replace(salida, destino_final)
        conexion = request.app.state.db
        cursor = conexion.execute(
            """
            INSERT INTO fotos (
                osm_id, osm_usuario, ruta, lat, lon, direccion_camara, fecha,
                tipo_pregunta, tipo_objeto, id_objeto, respuesta,
                regiones_difuminadas, guardado_en
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                identidad.osm_id,
                identidad.osm_usuario,
                destino_final,
                lat,
                lon,
                direccion_camara,
                fecha,
                tipo_pregunta,
                tipo_objeto,
                id_objeto,
                respuesta,
                int(informe["total"]),
                _ahora_utc(),
            ),
        )
        conexion.commit()
        foto_id = int(cursor.lastrowid)
        log.info("photo_saved id=%s regions=%s", foto_id, informe["total"])
        return {"id": foto_id, "regiones_difuminadas": int(informe["total"])}
    except HTTPException:
        if destino_final and os.path.isfile(destino_final):
            _borrar_arbol(destino_final)
        raise
    except Exception:
        if destino_final and os.path.isfile(destino_final):
            _borrar_arbol(destino_final)
        log.warning("photo_upload_failed")
        raise HTTPException(
            status_code=500,
            detail="No se pudo guardar la foto. No se conservó el original.",
        )
    finally:
        _borrar_arbol(trabajo)


def borrar_fotos_de_usuario(conexion, osm_id: int) -> int:
    filas = conexion.execute("SELECT id, ruta FROM fotos WHERE osm_id = ?", (osm_id,)).fetchall()
    for fila in filas:
        _borrar_arbol(fila["ruta"])
    conexion.execute("DELETE FROM fotos WHERE osm_id = ?", (osm_id,))
    conexion.commit()
    return len(filas)


def revocar_aceptaciones(conexion, osm_id: int) -> None:
    conexion.execute("UPDATE aceptaciones SET revocada = 1 WHERE osm_id = ?", (osm_id,))
    conexion.commit()


@router.delete("/v1/fotos/{foto_id}")
def borrar_foto(
    foto_id: int,
    request: Request,
    identidad: Identidad = Depends(identidad_api),
) -> dict:
    conexion = request.app.state.db
    fila = conexion.execute(
        "SELECT id, osm_id, ruta FROM fotos WHERE id = ?",
        (foto_id,),
    ).fetchone()
    # Another user's photo is reported as missing so foreign ids are not revealed.
    if fila is None or int(fila["osm_id"]) != identidad.osm_id:
        raise HTTPException(status_code=404, detail="No se encontró esa foto.")
    _borrar_arbol(fila["ruta"])
    conexion.execute("DELETE FROM fotos WHERE id = ?", (foto_id,))
    conexion.commit()
    log.info("photo_deleted id=%s", foto_id)
    return {"borrada": True, "id": foto_id}


def _marcar_solicitud_titular(conexion, osm_id: int, cuando: str) -> tuple[int, int, int]:
    fotos = conexion.execute("SELECT id FROM fotos WHERE osm_id = ?", (osm_id,)).fetchall()
    audios = conexion.execute("SELECT id FROM audios WHERE osm_id = ?", (osm_id,)).fetchall()
    trazas = conexion.execute("SELECT id FROM trazas WHERE osm_id = ?", (osm_id,)).fetchall()
    for fila in fotos:
        marcar(conexion, "fotos", int(fila["id"]), "solicitud_titular", None, cuando)
    for fila in audios:
        marcar(conexion, "audios", int(fila["id"]), "solicitud_titular", None, cuando)
    for fila in trazas:
        marcar(conexion, "trazas", int(fila["id"]), "solicitud_titular", None, cuando)
    conexion.commit()
    return len(fotos), len(audios), len(trazas)


@router.delete("/v1/mis-datos")
def borrar_mis_datos(
    request: Request,
    identidad: Identidad = Depends(identidad_api),
) -> dict:
    config = request.app.state.config
    conexion = request.app.state.db
    ahora = _ahora_utc()
    if config.supresion_modo == "procesado":
        fotos, audios, trazas = _marcar_solicitud_titular(conexion, identidad.osm_id, ahora)
        from receptor.temporales import borrar_temporales_de_usuario

        temporales = borrar_temporales_de_usuario(conexion, identidad.osm_id)
        cache = getattr(request.app.state, "cache_geojson_temporales", None)
        if cache is not None:
            cache.invalidar()
        revocar_aceptaciones(conexion, identidad.osm_id)
        fecha = iso_utc(parse_utc(ahora) + timedelta(days=config.dias_supresion))
        log.info(
            "user_data_marked photos=%s audios=%s traces=%s temporaries=%s",
            fotos,
            audios,
            trazas,
            temporales,
        )
        return {
            "fotos_marcadas": fotos,
            "audios_marcados": audios,
            "trazas_marcadas": trazas,
            "temporales_borrados": temporales,
            "aceptaciones_revocadas": True,
            "fecha_borrado": fecha,
            "modo": "procesado",
        }
    borradas = borrar_fotos_de_usuario(conexion, identidad.osm_id)
    audios_borrados = borrar_audios_de_usuario(conexion, identidad.osm_id)
    trazas_borradas = borrar_trazas_de_usuario(conexion, identidad.osm_id)
    from receptor.temporales import borrar_temporales_de_usuario

    temporales = borrar_temporales_de_usuario(conexion, identidad.osm_id)
    cache = getattr(request.app.state, "cache_geojson_temporales", None)
    if cache is not None:
        cache.invalidar()
    revocar_aceptaciones(conexion, identidad.osm_id)
    log.info(
        "user_data_deleted photos=%s audios=%s traces=%s temporaries=%s",
        borradas,
        audios_borrados,
        trazas_borradas,
        temporales,
    )
    return {
        "fotos_borradas": borradas,
        "audios_borrados": audios_borrados,
        "trazas_borradas": trazas_borradas,
        "temporales_borrados": temporales,
        "aceptaciones_revocadas": True,
        "fecha_borrado": ahora,
        "modo": "inmediata",
    }
