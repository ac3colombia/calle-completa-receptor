"""Fake Mapillary uploader. Tests never log in to Mapillary."""

from __future__ import annotations

from receptor.mapillary import ErrorSubidaMapillary, SubidorMapillary


class SubidorFalso(SubidorMapillary):
    def __init__(self, fallar: bool = False):
        self.fallar = fallar
        self.zips: list[bytes] = []
        self.cuentas = 0

    def comprobar_cuenta(self) -> None:
        self.cuentas += 1
        if self.fallar:
            raise ErrorSubidaMapillary("fallo de cuenta de prueba")

    def subir_zip(self, contenido: bytes) -> str:
        if self.fallar:
            raise ErrorSubidaMapillary("fallo de subida de prueba")
        self.zips.append(contenido)
        return f"cluster-falso-{len(self.zips)}"
