"""Coordinator audit log. Rows store numeric OSM ids, never usernames or tokens."""

from __future__ import annotations

from datetime import datetime, timezone


def ahora_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def registrar(conexion, coordinador_osm_id: int | None, accion: str, objetivo: str | None = None, detalle: str | None = None) -> None:
    conexion.execute(
        """
        INSERT INTO auditoria (fecha_utc, coordinador_osm_id, accion, objetivo, detalle)
        VALUES (?, ?, ?, ?, ?)
        """,
        (ahora_utc(), coordinador_osm_id, accion, objetivo, detalle),
    )
    conexion.commit()
