"""Daily retention and orphan quarantine cleanup. Logs counts only."""

from __future__ import annotations

import argparse
import logging
import os
import time
from datetime import datetime, timezone

from receptor.config import cargar_config
from receptor.db import inicializar
from receptor.procesado import borrar_archivo, vencio

log = logging.getLogger("receptor")


def _mtime(ruta: str) -> float:
    try:
        return os.path.getmtime(ruta)
    except OSError:
        return 0.0


def _borrar_fila(conexion, tabla: str, fila) -> None:
    borrar_archivo(fila["ruta"] if "ruta" in fila.keys() else None)
    if tabla == "audios":
        # The transcript lives on the same row and disappears with it.
        conexion.execute("UPDATE audios SET texto = NULL WHERE id = ?", (fila["id"],))
    conexion.execute(f"DELETE FROM {tabla} WHERE id = ?", (fila["id"],))


def ejecutar(config=None, ahora: datetime | None = None) -> dict:
    config = config or cargar_config()
    ahora = ahora or datetime.now(timezone.utc)
    conexion = inicializar(config)

    fotos_procesadas = 0
    fotos_pendientes = 0
    solicitudes = 0
    for fila in conexion.execute("SELECT * FROM fotos").fetchall():
        if not vencio(fila, config, ahora):
            continue
        _borrar_fila(conexion, "fotos", fila)
        if fila["motivo_procesado"] == "solicitud_titular":
            solicitudes += 1
        elif fila["procesado_en"]:
            fotos_procesadas += 1
        else:
            fotos_pendientes += 1
    conexion.commit()

    audios_procesados = 0
    audios_pendientes = 0
    for fila in conexion.execute("SELECT * FROM audios").fetchall():
        if not vencio(fila, config, ahora):
            continue
        _borrar_fila(conexion, "audios", fila)
        if fila["motivo_procesado"] == "solicitud_titular":
            solicitudes += 1
        elif fila["procesado_en"]:
            audios_procesados += 1
        else:
            audios_pendientes += 1
    conexion.commit()

    trazas_procesadas = 0
    trazas_pendientes = 0
    for fila in conexion.execute("SELECT * FROM trazas").fetchall():
        if not vencio(fila, config, ahora):
            continue
        _borrar_fila(conexion, "trazas", fila)
        if fila["motivo_procesado"] == "solicitud_titular":
            solicitudes += 1
        elif fila["procesado_en"]:
            trazas_procesadas += 1
        else:
            trazas_pendientes += 1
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
    filas = conexion.execute("SELECT id, ruta, motivo_procesado FROM fotos").fetchall()
    conocidas = set()
    for fila in filas:
        if fila["ruta"]:
            conocidas.add(os.path.abspath(fila["ruta"]))
        # A poor-blur row is kept on purpose after its image file is removed.
        if fila["motivo_procesado"] == "difuminado_deficiente":
            continue
        if not fila["ruta"] or not os.path.isfile(fila["ruta"]):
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

    filas_traza = conexion.execute("SELECT id, ruta FROM trazas").fetchall()
    trazas_conocidas = set()
    for fila in filas_traza:
        if fila["ruta"]:
            trazas_conocidas.add(os.path.abspath(fila["ruta"]))
        if not fila["ruta"] or not os.path.isfile(fila["ruta"]):
            conexion.execute("DELETE FROM trazas WHERE id = ?", (fila["id"],))
            inconsistencias += 1
    conexion.commit()

    if os.path.isdir(config.ruta_trazas):
        for nombre in os.listdir(config.ruta_trazas):
            ruta = os.path.abspath(os.path.join(config.ruta_trazas, nombre))
            if os.path.isfile(ruta) and ruta not in trazas_conocidas:
                try:
                    os.remove(ruta)
                except OSError:
                    pass
                inconsistencias += 1

    resumen = {
        "fotos_procesadas_borradas": fotos_procesadas,
        "fotos_pendientes_borradas": fotos_pendientes,
        "audios_procesados_borrados": audios_procesados,
        "audios_pendientes_borrados": audios_pendientes,
        "trazas_procesadas_borradas": trazas_procesadas,
        "trazas_pendientes_borradas": trazas_pendientes,
        "solicitudes_borradas": solicitudes,
        "huerfanos_borrados": huerfanos,
        "inconsistencias": inconsistencias,
        # Previous tests looked for these age-deletion counts.
        "fotos_borradas_por_antiguedad": fotos_pendientes + fotos_procesadas,
        "audios_borrados_por_antiguedad": audios_pendientes + audios_procesados,
        "trazas_borradas_por_antiguedad": trazas_pendientes + trazas_procesadas,
    }
    log.info(
        "retention processed_photos=%s pending_photos=%s processed_audios=%s pending_audios=%s processed_traces=%s pending_traces=%s requests=%s orphans=%s inconsistencies=%s",
        fotos_procesadas,
        fotos_pendientes,
        audios_procesados,
        audios_pendientes,
        trazas_procesadas,
        trazas_pendientes,
        solicitudes,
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
