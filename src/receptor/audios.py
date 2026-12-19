"""Voice-note upload: quarantine, content checks, metadata stripping, and storage."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile

from receptor.aceptaciones import aceptacion_con_audio
from receptor.identidad import Identidad
from receptor.limites import comprobar_tope_diario_audios, comprobar_tope_disco, identidad_api
from receptor.transcribir import ErrorTranscripcion, transcribir

log = logging.getLogger("receptor")
router = APIRouter()

TIPOS_OBJETO = frozenset({"node", "way", "relation"})
FFMPEG_TIMEOUT = 30
PCM_TASA = 16000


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


def _exigir_aceptacion_audio(request: Request, identidad: Identidad) -> None:
    config = request.app.state.config
    fila = aceptacion_con_audio(request.app.state.db, identidad.osm_id, config.texto_aceptacion_version)
    if fila is None:
        raise HTTPException(
            status_code=403,
            detail="Hace falta una aceptación vigente con autoriza_audio verdadero para guardar audios.",
        )


def validar_metadatos_audio(
    fecha: str,
    tipo_objeto: str | None,
    id_objeto: str | None,
) -> tuple[str | None, str | None]:
    if not _fecha_iso8601(fecha):
        raise HTTPException(status_code=400, detail="La fecha debe estar en ISO 8601.")
    tipo = (tipo_objeto or "").strip() or None
    ident = (id_objeto or "").strip() or None
    if tipo is None and ident is None:
        return None, None
    if tipo is None or ident is None:
        raise HTTPException(
            status_code=400,
            detail="El tipo y el id de objeto OSM deben enviarse juntos.",
        )
    if _tiene_control(tipo) or _tiene_control(ident) or len(tipo) > 200 or len(ident) > 200:
        raise HTTPException(status_code=400, detail="El objeto OSM no es válido.")
    if tipo not in TIPOS_OBJETO:
        raise HTTPException(status_code=400, detail="El tipo de objeto debe ser node, way o relation.")
    if not ident.isdigit():
        raise HTTPException(status_code=400, detail="El id de objeto debe contener solo dígitos.")
    return tipo, ident


def detectar_contenedor(contenido: bytes) -> str | None:
    """Return 'ogg' or 'mp4' from magic bytes. Filename and Content-Type are ignored."""
    if contenido.startswith(b"OggS"):
        return "ogg"
    if len(contenido) >= 12 and contenido[4:8] == b"ftyp":
        return "mp4"
    return None


def _correr(comando: list[str], entrada: bytes | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            comando,
            input=entrada,
            capture_output=True,
            timeout=FFMPEG_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(
            status_code=400,
            detail="No se pudo leer el audio. El archivo debe ser Ogg Opus o MP4 AAC.",
        ) from exc


def inspeccionar_codec(ruta: str, contenedor: str) -> str:
    resultado = _correr(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name",
            "-of",
            "json",
            ruta,
        ]
    )
    if resultado.returncode != 0:
        raise HTTPException(
            status_code=400,
            detail="El archivo debe ser audio Ogg Opus o MP4 AAC.",
        )
    try:
        datos = json.loads(resultado.stdout.decode("utf-8") or "{}")
        corrientes = datos.get("streams") or []
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(
            status_code=400,
            detail="El archivo debe ser audio Ogg Opus o MP4 AAC.",
        ) from exc
    codecs_audio = [
        str(item.get("codec_name") or "").lower()
        for item in corrientes
        if item.get("codec_type") == "audio"
    ]
    if len(codecs_audio) != 1:
        raise HTTPException(
            status_code=400,
            detail="El archivo debe ser audio Ogg Opus o MP4 AAC.",
        )
    codec = codecs_audio[0]
    if contenedor == "ogg" and codec == "opus":
        return "ogg"
    if contenedor == "mp4" and codec == "aac":
        return "mp4"
    raise HTTPException(
        status_code=400,
        detail="El archivo debe ser audio Ogg Opus o MP4 AAC.",
    )


def duracion_real_segundos(ruta: str) -> float:
    """Measure duration from decoded PCM, not from container metadata."""
    resultado = _correr(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            ruta,
            "-ac",
            "1",
            "-ar",
            str(PCM_TASA),
            "-f",
            "s16le",
            "pipe:1",
        ]
    )
    if resultado.returncode != 0 or not resultado.stdout:
        raise HTTPException(
            status_code=400,
            detail="No se pudo medir la duración real del audio.",
        )
    muestras = len(resultado.stdout) // 2
    return muestras / float(PCM_TASA)


def quitar_metadatos(origen: str, destino: str, formato: str) -> None:
    codec = "copy"
    comando = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-i",
        origen,
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-vn",
        "-c:a",
        codec,
        destino,
    ]
    resultado = _correr(comando)
    if resultado.returncode != 0 or not os.path.isfile(destino) or os.path.getsize(destino) == 0:
        recode = "libopus" if formato == "ogg" else "aac"
        comando[-2] = recode
        resultado = _correr(comando)
    if resultado.returncode != 0 or not os.path.isfile(destino) or os.path.getsize(destino) == 0:
        raise HTTPException(
            status_code=400,
            detail="No se pudieron quitar los metadatos del audio.",
        )


@router.post("/v1/audios")
async def subir_audio(
    request: Request,
    identidad: Identidad = Depends(identidad_api),
    archivo: UploadFile = File(...),
    lat: float = Form(...),
    lon: float = Form(...),
    fecha: str = Form(...),
    autoriza_guardar: str | None = Form(None),
    tipo_objeto: str | None = Form(None),
    id_objeto: str | None = Form(None),
) -> dict:
    config = request.app.state.config
    if config.audio_modo == "POR_DECIDIR":
        raise HTTPException(
            status_code=503,
            detail=(
                "AUDIO_MODO sigue en POR_DECIDIR. El servicio no adivina si debe "
                "guardar el audio o solo el texto. Configure guardar o solo_texto."
            ),
        )
    _exigir_aceptacion_audio(request, identidad)
    if not _verdadero(autoriza_guardar):
        raise HTTPException(status_code=400, detail="Debe autorizar el guardado del audio.")
    tipo_objeto, id_objeto = validar_metadatos_audio(fecha, tipo_objeto, id_objeto)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(status_code=400, detail="La posición no es válida.")

    contenido = await archivo.read()
    tope = config.max_audio_kb * 1024
    if len(contenido) > tope:
        raise HTTPException(status_code=413, detail="El audio supera el tamaño máximo permitido.")
    contenedor = detectar_contenedor(contenido)
    if contenedor is None:
        raise HTTPException(status_code=400, detail="El archivo debe ser audio Ogg Opus o MP4 AAC.")
    comprobar_tope_diario_audios(request.app.state.db, config, identidad.osm_id)
    comprobar_tope_disco(config, len(contenido))

    trabajo = os.path.join(config.ruta_cuarentena, uuid.uuid4().hex)
    os.makedirs(trabajo, exist_ok=False)
    original = os.path.join(trabajo, "original.bin")
    limpio = os.path.join(trabajo, "limpio.ogg" if contenedor == "ogg" else "limpio.m4a")
    destino_final = None
    try:
        with open(original, "wb") as fh:
            fh.write(contenido)
        formato = inspeccionar_codec(original, contenedor)
        duracion = duracion_real_segundos(original)
        if duracion <= 0:
            raise HTTPException(status_code=400, detail="No se pudo medir la duración real del audio.")
        if duracion > config.max_audio_segundos:
            raise HTTPException(
                status_code=400,
                detail="El audio supera la duración máxima permitida.",
            )
        quitar_metadatos(original, limpio, formato)
        comprobar_tope_disco(config, os.path.getsize(limpio))

        texto = None
        ruta_guardada = None
        if config.audio_modo == "solo_texto":
            try:
                texto = transcribir(limpio)
            except ErrorTranscripcion:
                log.warning("audio_transcription_failed")
                raise HTTPException(
                    status_code=500,
                    detail="No se pudo transcribir el audio. No se guardó ningún archivo.",
                )
            if texto is None:
                raise HTTPException(
                    status_code=500,
                    detail="No se pudo transcribir el audio. No se guardó ningún archivo.",
                )
        elif config.audio_modo == "guardar":
            nombre = f"{uuid.uuid4().hex}.{'ogg' if formato == 'ogg' else 'm4a'}"
            destino_final = os.path.join(config.ruta_audios, nombre)
            os.replace(limpio, destino_final)
            ruta_guardada = destino_final
            try:
                texto = transcribir(destino_final)
            except ErrorTranscripcion:
                # Keep the audio even when the local model cannot transcribe it.
                log.warning("audio_transcription_failed")
                texto = ""
            if texto is None:
                texto = ""
        else:
            raise HTTPException(
                status_code=503,
                detail="AUDIO_MODO no está configurado. No se aceptan audios.",
            )

        conexion = request.app.state.db
        cursor = conexion.execute(
            """
            INSERT INTO audios (
                osm_id, osm_usuario, ruta, texto, lat, lon, fecha,
                tipo_objeto, id_objeto, formato, duracion_segundos, guardado_en
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                identidad.osm_id,
                identidad.osm_usuario,
                ruta_guardada,
                texto,
                lat,
                lon,
                fecha,
                tipo_objeto,
                id_objeto,
                formato,
                round(duracion, 3),
                _ahora_utc(),
            ),
        )
        conexion.commit()
        audio_id = int(cursor.lastrowid)
        log.info("audio_saved id=%s mode=%s", audio_id, config.audio_modo)
        cuerpo = {"id": audio_id, "modo": config.audio_modo}
        if texto is not None:
            cuerpo["texto"] = texto
        return cuerpo
    except HTTPException:
        if destino_final:
            _borrar_arbol(destino_final)
        raise
    except Exception:
        if destino_final:
            _borrar_arbol(destino_final)
        log.warning("audio_upload_failed")
        raise HTTPException(
            status_code=500,
            detail="No se pudo guardar el audio. No se conservó el original.",
        )
    finally:
        _borrar_arbol(trabajo)


def borrar_audios_de_usuario(conexion, osm_id: int) -> int:
    filas = conexion.execute("SELECT id, ruta FROM audios WHERE osm_id = ?", (osm_id,)).fetchall()
    for fila in filas:
        _borrar_arbol(fila["ruta"])
    conexion.execute("DELETE FROM audios WHERE osm_id = ?", (osm_id,))
    conexion.commit()
    return len(filas)


@router.delete("/v1/audios/{audio_id}")
def borrar_audio(
    audio_id: int,
    request: Request,
    identidad: Identidad = Depends(identidad_api),
) -> dict:
    conexion = request.app.state.db
    fila = conexion.execute(
        "SELECT id, osm_id, ruta FROM audios WHERE id = ?",
        (audio_id,),
    ).fetchone()
    # Another user's audio is reported as missing so foreign ids are not revealed.
    if fila is None or int(fila["osm_id"]) != identidad.osm_id:
        raise HTTPException(status_code=404, detail="No se encontró ese audio.")
    _borrar_arbol(fila["ruta"])
    conexion.execute("DELETE FROM audios WHERE id = ?", (audio_id,))
    conexion.commit()
    log.info("audio_deleted id=%s", audio_id)
    return {"borrado": True, "id": audio_id}
