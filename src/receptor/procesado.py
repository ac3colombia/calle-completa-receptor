"""Pending and processed state for photos and voice notes."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from receptor.config import Config

MOTIVOS = frozenset({"uso_terminado", "solicitud_titular", "difuminado_deficiente"})
MOTIVOS_SIN_DESHACER = frozenset({"solicitud_titular", "difuminado_deficiente"})


def ahora_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_utc(valor: str) -> datetime:
    texto = valor[:-1] + "+00:00" if valor.endswith("Z") else valor
    momento = datetime.fromisoformat(texto)
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=timezone.utc)
    return momento.astimezone(timezone.utc)


def iso_utc(momento: datetime) -> str:
    return momento.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def estado_de(fila) -> str:
    return "procesado" if fila["procesado_en"] else "pendiente"


def oculto(fila) -> bool:
    """A holder request hides the item from coordination until it is deleted."""
    return fila["motivo_procesado"] == "solicitud_titular"


def plazo_dias(fila, config: Config) -> int:
    if fila["motivo_procesado"] == "solicitud_titular":
        return config.dias_supresion
    if fila["procesado_en"]:
        return config.dias_tras_procesado
    return config.retencion_maxima_dias


def fecha_borrado(fila, config: Config) -> str:
    base = fila["procesado_en"] or fila["guardado_en"]
    return iso_utc(parse_utc(base) + timedelta(days=plazo_dias(fila, config)))


def borrar_archivo(ruta: str | None) -> None:
    if ruta and os.path.isfile(ruta):
        try:
            os.remove(ruta)
        except OSError:
            pass


def marcar(
    conexion,
    tabla: str,
    fila_id: int,
    motivo: str,
    coordinador_osm_id: int | None,
    cuando: str | None = None,
) -> None:
    if motivo not in MOTIVOS:
        raise ValueError(motivo)
    if tabla not in {"fotos", "audios", "trazas"}:
        raise ValueError(tabla)
    conexion.execute(
        f"""
        UPDATE {tabla}
        SET procesado_en = ?, procesado_por = ?, motivo_procesado = ?
        WHERE id = ?
        """,
        (cuando or ahora_utc(), coordinador_osm_id, motivo, fila_id),
    )


def deshacer(conexion, tabla: str, fila_id: int) -> bool:
    if tabla not in {"fotos", "audios", "trazas"}:
        raise ValueError(tabla)
    fila = conexion.execute(
        f"SELECT procesado_en, motivo_procesado FROM {tabla} WHERE id = ?",
        (fila_id,),
    ).fetchone()
    if fila is None or not fila["procesado_en"]:
        return False
    if fila["motivo_procesado"] in MOTIVOS_SIN_DESHACER:
        return False
    conexion.execute(
        f"""
        UPDATE {tabla}
        SET procesado_en = NULL, procesado_por = NULL, motivo_procesado = NULL
        WHERE id = ?
        """,
        (fila_id,),
    )
    return True


def vencio(fila, config: Config, ahora: datetime) -> bool:
    limite = ahora - timedelta(days=plazo_dias(fila, config))
    base = fila["procesado_en"] or fila["guardado_en"]
    return parse_utc(base) < limite
