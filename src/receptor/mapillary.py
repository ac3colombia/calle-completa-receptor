"""Batch upload of coordinator-reviewed photos to Mapillary.

The official CLI writes credentials to a config file and skips photos by its
own duplicate rules. This module uses the documented Mapillary upload API so
the token stays in the process environment and each photo is marked published
only after its sequence upload succeeds.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import math
import os
import time
import zipfile
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import piexif
from PIL import Image

from receptor.config import Config, cargar_config
from receptor.db import inicializar
from receptor.procesado import ahora_utc, iso_utc, parse_utc

log = logging.getLogger("receptor")

BOGOTA = ZoneInfo("America/Bogota")
GRAPH = "https://graph.mapillary.com"
RUPLOAD = "https://rupload.facebook.com/mapillary_public_uploads"
CORTE_SEGUNDOS = 60
CORTE_METROS = 100
TOPE_SECUENCIA = 1000
TIEMPO_HTTP = 60.0


class ErrorSubidaMapillary(Exception):
    """The Mapillary upload failed. Callers must leave the photos unpublished."""


class SubidorMapillary:
    """Upload one Mapillary sequence zip. Tests replace this with a fake."""

    def comprobar_cuenta(self) -> None:
        raise NotImplementedError

    def subir_zip(self, contenido: bytes) -> str:
        raise NotImplementedError


class SubidorHttp(SubidorMapillary):
    """Documented Mapillary upload: rupload chunks, then finish_upload."""

    def __init__(self, config: Config):
        self._config = config
        self._token = config.mapillary_token

    def _cabeceras(self) -> dict[str, str]:
        return {
            "Authorization": f"OAuth {self._token}",
            "User-Agent": self._config.user_agent,
        }

    def comprobar_cuenta(self) -> None:
        try:
            respuesta = httpx.get(
                f"{GRAPH}/me",
                params={"fields": "id,username"},
                headers=self._cabeceras(),
                timeout=TIEMPO_HTTP,
            )
        except httpx.HTTPError as exc:
            raise ErrorSubidaMapillary("No se pudo comprobar la cuenta de Mapillary.") from exc
        if respuesta.status_code in {401, 403}:
            raise ErrorSubidaMapillary("Mapillary rechazó el acceso.")
        if respuesta.status_code != 200:
            raise ErrorSubidaMapillary("No se pudo comprobar la cuenta de Mapillary.")
        try:
            usuario = str(respuesta.json().get("username") or "")
        except ValueError as exc:
            raise ErrorSubidaMapillary("No se pudo comprobar la cuenta de Mapillary.") from exc
        if usuario.lower() != self._config.mapillary_usuario.lower():
            raise ErrorSubidaMapillary("La cuenta de Mapillary no coincide con MAPILLARY_USUARIO.")

    def subir_zip(self, contenido: bytes) -> str:
        clave = f"mly_tools_{hashlib.md5(contenido).hexdigest()}.zip"
        try:
            manejador = self._subir_bytes(clave, contenido)
            return self._terminar(manejador)
        except ErrorSubidaMapillary:
            raise
        except httpx.HTTPError as exc:
            raise ErrorSubidaMapillary("No se pudo subir el lote a Mapillary.") from exc

    def _subir_bytes(self, clave: str, contenido: bytes) -> str:
        desplazamiento = 0
        try:
            consulta = httpx.get(
                f"{RUPLOAD}/{clave}",
                headers=self._cabeceras(),
                timeout=TIEMPO_HTTP,
            )
            if consulta.status_code == 200:
                desplazamiento = int(consulta.json().get("offset") or 0)
        except (httpx.HTTPError, ValueError, TypeError):
            desplazamiento = 0
        if desplazamiento > len(contenido):
            desplazamiento = 0
        respuesta = httpx.post(
            f"{RUPLOAD}/{clave}",
            headers={**self._cabeceras(), "Offset": str(desplazamiento), "X-Entity-Name": clave},
            content=contenido[desplazamiento:],
            timeout=TIEMPO_HTTP,
        )
        if respuesta.status_code in {401, 403}:
            raise ErrorSubidaMapillary("Mapillary rechazó el acceso.")
        if respuesta.status_code != 200:
            raise ErrorSubidaMapillary("No se pudo subir el lote a Mapillary.")
        try:
            manejador = respuesta.json()["h"]
        except (ValueError, KeyError, TypeError) as exc:
            raise ErrorSubidaMapillary("Mapillary no devolvió el identificador de la subida.") from exc
        if not manejador:
            raise ErrorSubidaMapillary("Mapillary no devolvió el identificador de la subida.")
        return str(manejador)

    def _terminar(self, manejador: str) -> str:
        cuerpo: dict[str, str] = {"file_handle": manejador, "file_type": "zip"}
        if self._config.mapillary_organizacion:
            cuerpo["organization_id"] = self._config.mapillary_organizacion
        respuesta = httpx.post(
            f"{GRAPH}/finish_upload",
            headers={**self._cabeceras(), "Content-Type": "application/json"},
            json=cuerpo,
            timeout=TIEMPO_HTTP,
        )
        if respuesta.status_code in {401, 403}:
            raise ErrorSubidaMapillary("Mapillary rechazó el acceso.")
        if respuesta.status_code != 200:
            raise ErrorSubidaMapillary("Mapillary no confirmó la subida.")
        try:
            datos = respuesta.json()
        except ValueError:
            datos = {}
        cluster = datos.get("cluster_id") or datos.get("id") or manejador
        return str(cluster)


def crear_subidor(config: Config) -> SubidorMapillary:
    return SubidorHttp(config)


def foto_revisada(fila) -> bool:
    """A coordinator finished review: blur accepted and the photo marked used."""
    if fila["procesado_en"] is None:
        return False
    if fila["motivo_procesado"] != "uso_terminado":
        return False
    if fila["difuminado_ok"] is None or int(fila["difuminado_ok"]) != 1:
        return False
    if fila["publicada_en"]:
        return False
    if not fila["ruta"] or not os.path.isfile(fila["ruta"]):
        return False
    return True


def domingo_despues(procesado_en: str) -> date:
    """The Sunday after the review date in America/Bogota. A Sunday review waits a week."""
    dia = parse_utc(procesado_en).astimezone(BOGOTA).date()
    faltan = (6 - dia.weekday()) % 7
    if faltan == 0:
        faltan = 7
    return dia + timedelta(days=faltan)


def vence_el_domingo(fila, ahora: datetime) -> bool:
    hoy = ahora.astimezone(BOGOTA).date()
    return hoy >= domingo_despues(fila["procesado_en"])


def _dms(valor: float) -> tuple:
    valor = abs(valor)
    grados = int(valor)
    minutos_f = (valor - grados) * 60
    minutos = int(minutos_f)
    segundos = round((minutos_f - minutos) * 60 * 10000)
    return ((grados, 1), (minutos, 1), (segundos, 10000))


def momento_captura(fecha: str) -> datetime:
    texto = fecha[:-1] + "+00:00" if fecha.endswith("Z") else fecha
    try:
        momento = datetime.fromisoformat(texto)
    except ValueError:
        momento = datetime.strptime(fecha[:10], "%Y-%m-%d")
    if momento.tzinfo is None:
        if len(fecha.strip()) <= 10:
            # Date-only captures stay on that calendar day in Bogota.
            momento = datetime(momento.year, momento.month, momento.day, 12, 0, 0, tzinfo=BOGOTA)
        else:
            momento = momento.replace(tzinfo=timezone.utc)
    return momento.astimezone(timezone.utc)


def jpeg_para_mapillary(fila) -> bytes:
    """Write GPS and capture time on a copy. The stored JPEG is not modified."""
    with Image.open(fila["ruta"]) as imagen:
        limpia = imagen.convert("RGB")
        buffer = io.BytesIO()
        limpia.save(buffer, format="JPEG", quality=90)
    original = buffer.getvalue()
    captura = momento_captura(fila["fecha"])
    lat = float(fila["lat"])
    lon = float(fila["lon"])
    gps = {
        piexif.GPSIFD.GPSLatitudeRef: "N" if lat >= 0 else "S",
        piexif.GPSIFD.GPSLatitude: _dms(lat),
        piexif.GPSIFD.GPSLongitudeRef: "E" if lon >= 0 else "W",
        piexif.GPSIFD.GPSLongitude: _dms(lon),
        piexif.GPSIFD.GPSDateStamp: captura.strftime("%Y:%m:%d"),
        piexif.GPSIFD.GPSTimeStamp: ((captura.hour, 1), (captura.minute, 1), (captura.second, 1)),
    }
    direccion = fila["direccion_camara"]
    descripcion = {
        "MAPLatitude": round(lat, 7),
        "MAPLongitude": round(lon, 7),
        "MAPCaptureTime": captura.strftime("%Y_%m_%d_%H_%M_%S_%f")[:-3],
    }
    if direccion is not None:
        gps[piexif.GPSIFD.GPSImgDirectionRef] = "T"
        gps[piexif.GPSIFD.GPSImgDirection] = (int(round(float(direccion) * 100)), 100)
        descripcion["MAPCompassHeading"] = {
            "TrueHeading": round(float(direccion), 3),
            "MagneticHeading": round(float(direccion), 3),
        }
    exif = {
        "0th": {piexif.ImageIFD.ImageDescription: json.dumps(descripcion, sort_keys=True, separators=(",", ":"))},
        "Exif": {
            piexif.ExifIFD.DateTimeOriginal: captura.strftime("%Y:%m:%d %H:%M:%S"),
            piexif.ExifIFD.OffsetTimeOriginal: "+00:00",
        },
        "GPS": gps,
    }
    salida = io.BytesIO()
    piexif.insert(piexif.dump(exif), original, salida)
    return salida.getvalue()


def _metros(a, b) -> float:
    lat1, lon1 = math.radians(float(a["lat"])), math.radians(float(a["lon"]))
    lat2, lon2 = math.radians(float(b["lat"])), math.radians(float(b["lon"]))
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    haversine = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(haversine)))


def agrupar_secuencias(fotos: list) -> list[list]:
    """Group reviewed photos into Mapillary sequences by user, time, and distance."""
    ordenadas = sorted(fotos, key=lambda fila: (int(fila["osm_id"]), momento_captura(fila["fecha"]), int(fila["id"])))
    secuencias: list[list] = []
    actual: list = []
    for fila in ordenadas:
        if not actual:
            actual = [fila]
            continue
        previa = actual[-1]
        mismo_usuario = int(fila["osm_id"]) == int(previa["osm_id"])
        delta = (momento_captura(fila["fecha"]) - momento_captura(previa["fecha"])).total_seconds()
        lejos = _metros(previa, fila) > CORTE_METROS
        if (not mismo_usuario) or delta > CORTE_SEGUNDOS or lejos or len(actual) >= TOPE_SECUENCIA:
            secuencias.append(actual)
            actual = [fila]
        else:
            actual.append(fila)
    if actual:
        secuencias.append(actual)
    return secuencias


def armar_zip(copias: list[bytes]) -> bytes:
    buffer = io.BytesIO()
    huellas = []
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for indice, copia in enumerate(copias):
            info = zipfile.ZipInfo(f"{indice}.jpg", date_time=(1980, 1, 1, 0, 0, 0))
            zf.writestr(info, copia)
            huellas.append(hashlib.md5(copia).hexdigest())
        zf.comment = json.dumps(
            {"sequence_md5sum": hashlib.md5("".join(huellas).encode("ascii")).hexdigest()},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    return buffer.getvalue()


def fotos_revisadas(conexion) -> list:
    filas = conexion.execute("SELECT * FROM fotos ORDER BY id").fetchall()
    return [fila for fila in filas if foto_revisada(fila)]


def resumen_lote(conexion, ahora: datetime | None = None) -> dict:
    ahora = ahora or datetime.now(timezone.utc)
    revisadas = fotos_revisadas(conexion)
    listas = [fila for fila in revisadas if vence_el_domingo(fila, ahora)]
    espera = [fila for fila in revisadas if not vence_el_domingo(fila, ahora)]
    return {
        "revisadas": len(revisadas),
        "listas": len(listas),
        "espera_domingo": len(espera),
    }


def ejecutar_lote(
    config: Config,
    conexion,
    subidor: SubidorMapillary,
    ahora: datetime | None = None,
    exigir_domingo: bool = True,
) -> dict:
    """Upload the current reviewed batch. Failed photos stay unpublished."""
    ahora = ahora or datetime.now(timezone.utc)
    vacio = {"subidas": 0, "fallidas": 0, "omitidas": 0, "apagada": False}
    if not config.mapillary_activa:
        log.info("mapillary_disabled")
        return {**vacio, "apagada": True}
    candidatas = fotos_revisadas(conexion)
    if exigir_domingo:
        lote = [fila for fila in candidatas if vence_el_domingo(fila, ahora)]
    else:
        lote = candidatas
    if not lote:
        log.info("mapillary_batch empty")
        return vacio
    try:
        subidor.comprobar_cuenta()
    except ErrorSubidaMapillary:
        log.warning("mapillary_account_check_failed")
        return {"subidas": 0, "fallidas": len(lote), "omitidas": 0, "apagada": False}

    subidas = 0
    fallidas = 0
    omitidas = 0
    for secuencia in agrupar_secuencias(lote):
        copias = []
        ids = []
        for fila in secuencia:
            try:
                copias.append(jpeg_para_mapillary(fila))
                ids.append(int(fila["id"]))
            except Exception:
                omitidas += 1
                log.warning("mapillary_copy_failed id=%s", int(fila["id"]))
        if not copias:
            continue
        try:
            subidor.subir_zip(armar_zip(copias))
        except ErrorSubidaMapillary:
            fallidas += len(ids)
            log.warning("mapillary_sequence_failed photos=%s", len(ids))
            continue
        cuando = iso_utc(ahora) if ahora.tzinfo else ahora_utc()
        for foto_id in ids:
            conexion.execute(
                "UPDATE fotos SET publicada_en = ? WHERE id = ? AND publicada_en IS NULL",
                (cuando, foto_id),
            )
        conexion.commit()
        subidas += len(ids)
    log.info("mapillary_batch uploaded=%s failed=%s skipped=%s", subidas, fallidas, omitidas)
    return {"subidas": subidas, "fallidas": fallidas, "omitidas": omitidas, "apagada": False}


def ejecutar(config: Config | None = None, ahora: datetime | None = None, subidor: SubidorMapillary | None = None) -> dict:
    config = config or cargar_config()
    conexion = inicializar(config)
    try:
        return ejecutar_lote(
            config,
            conexion,
            subidor or crear_subidor(config),
            ahora=ahora,
            exigir_domingo=True,
        )
    finally:
        conexion.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--bucle", action="store_true")
    args = parser.parse_args()
    if not args.bucle:
        ejecutar()
        return
    while True:
        ejecutar()
        time.sleep(3600)


if __name__ == "__main__":
    main()
