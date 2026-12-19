"""Daily retention and orphan quarantine cleanup. Logs counts only."""

from __future__ import annotations

import argparse
import logging
import os
import time
from datetime import datetime, timedelta, timezone

from receptor.config import cargar_config
from receptor.db import inicializar

log = logging.getLogger("receptor")


def _mtime(ruta: str) -> float:
    try:
        return os.path.getmtime(ruta)
    except OSError:
        return 0.0


def ejecutar(config=None, ahora: datetime | None = None) -> dict:
    config = config or cargar_config()
    ahora = ahora or datetime.now(timezone.utc)
    conexion = inicializar(config)
    limite = ahora - timedelta(days=config.retencion_fotos_dias)
    limite_iso = limite.replace(microsecond=0).isoformat().replace("+00:00", "Z")

    filas = conexion.execute(
        "SELECT id, ruta, guardado_en FROM fotos WHERE guardado_en < ?",
        (limite_iso,),
    ).fetchall()
    borradas_edad = 0
    for fila in filas:
        if os.path.isfile(fila["ruta"]):
            try:
                os.remove(fila["ruta"])
            except OSError:
                pass
        conexion.execute("DELETE FROM fotos WHERE id = ?", (fila["id"],))
        borradas_edad += 1
    conexion.commit()

    limite_audio = ahora - timedelta(days=config.retencion_audios_dias)
    limite_audio_iso = limite_audio.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    filas_audio = conexion.execute(
        "SELECT id, ruta, guardado_en FROM audios WHERE guardado_en < ?",
        (limite_audio_iso,),
    ).fetchall()
    audios_edad = 0
    for fila in filas_audio:
        if fila["ruta"] and os.path.isfile(fila["ruta"]):
            try:
                os.remove(fila["ruta"])
            except OSError:
                pass
        conexion.execute("DELETE FROM audios WHERE id = ?", (fila["id"],))
        audios_edad += 1
    conexion.commit()

    huerfanos = 0
    corte = time.time() - 3600
    if os.path.isdir(config.ruta_cuarentena):
        for nombre in os.listdir(config.ruta_cuarentena):
            ruta = os.path.join(config.ruta_cuarentena, nombre)
            if _mtime(ruta) > corte:
                continue
            if os.path.isdir(ruta):
                for dirpath, _dirs, archivos in os.walk(ruta, topdown=False):
                    for archivo in archivos:
                        try:
                            os.remove(os.path.join(dirpath, archivo))
                        except OSError:
                            pass
                    try:
                        os.rmdir(dirpath)
                    except OSError:
                        pass
            elif os.path.isfile(ruta):
                try:
                    os.remove(ruta)
                except OSError:
                    pass
            huerfanos += 1

    inconsistencias = 0
    filas = conexion.execute("SELECT id, ruta FROM fotos").fetchall()
    conocidas = set()
    for fila in filas:
        conocidas.add(os.path.abspath(fila["ruta"]))
        if not os.path.isfile(fila["ruta"]):
            conexion.execute("DELETE FROM fotos WHERE id = ?", (fila["id"],))
            inconsistencias += 1
    conexion.commit()

    if os.path.isdir(config.ruta_fotos):
        for nombre in os.listdir(config.ruta_fotos):
            ruta = os.path.abspath(os.path.join(config.ruta_fotos, nombre))
            if os.path.isfile(ruta) and ruta not in conocidas:
                try:
                    os.remove(ruta)
                except OSError:
                    pass
                inconsistencias += 1

    filas_audio = conexion.execute("SELECT id, ruta FROM audios").fetchall()
    audios_conocidos = set()
    for fila in filas_audio:
        if not fila["ruta"]:
            continue
        audios_conocidos.add(os.path.abspath(fila["ruta"]))
        if not os.path.isfile(fila["ruta"]):
            conexion.execute("DELETE FROM audios WHERE id = ?", (fila["id"],))
            inconsistencias += 1
    conexion.commit()

    if os.path.isdir(config.ruta_audios):
        for nombre in os.listdir(config.ruta_audios):
            ruta = os.path.abspath(os.path.join(config.ruta_audios, nombre))
            if os.path.isfile(ruta) and ruta not in audios_conocidos:
                try:
                    os.remove(ruta)
                except OSError:
                    pass
                inconsistencias += 1

    resumen = {
        "fotos_borradas_por_antiguedad": borradas_edad,
        "audios_borrados_por_antiguedad": audios_edad,
        "huerfanos_borrados": huerfanos,
        "inconsistencias": inconsistencias,
    }
    log.info(
        "retention photos_deleted=%s audios_deleted=%s orphans_deleted=%s inconsistencies=%s",
        borradas_edad,
        audios_edad,
        huerfanos,
        inconsistencias,
    )
    conexion.close()
    return resumen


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
        time.sleep(24 * 3600)


if __name__ == "__main__":
    main()
