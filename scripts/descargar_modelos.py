#!/usr/bin/env python3
"""Download pinned ONNX models and verify size and SHA-256.

Run at image build or as a documented setup step. Do not call this during a request.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
MANIFIESTO = RAIZ / "modelos" / "manifiesto.json"


def sha256_archivo(ruta: Path) -> str:
    digest = hashlib.sha256()
    with ruta.open("rb") as fh:
        for bloque in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(bloque)
    return digest.hexdigest()


def verificar(ruta: Path, esperado_bytes: int, esperado_sha: str) -> None:
    tamano = ruta.stat().st_size
    if tamano != esperado_bytes:
        raise SystemExit(f"{ruta.name}: tamaño {tamano}, se esperaba {esperado_bytes}")
    actual = sha256_archivo(ruta)
    if actual != esperado_sha:
        raise SystemExit(f"{ruta.name}: SHA-256 no coincide")


def descargar(url: str, destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_suffix(destino.suffix + ".parcial")
    peticion = urllib.request.Request(url, headers={"User-Agent": "CalleCompletaReceptor-setup"})
    with urllib.request.urlopen(peticion, timeout=120) as respuesta, temporal.open("wb") as fh:
        while True:
            bloque = respuesta.read(1024 * 1024)
            if not bloque:
                break
            fh.write(bloque)
    temporal.replace(destino)


def main() -> int:
    parser = argparse.ArgumentParser(description="Descarga y verifica los modelos fijados.")
    parser.add_argument("--destino", default=str(RAIZ / "modelos"))
    parser.add_argument("--solo-verificar", action="store_true")
    args = parser.parse_args()
    destino = Path(args.destino)
    manifiesto = json.loads(MANIFIESTO.read_text(encoding="utf-8"))
    pendientes = [(destino, modelo) for modelo in manifiesto["modelos"]]
    pendientes.extend(
        (destino / "faster-whisper-tiny", modelo) for modelo in manifiesto.get("transcripcion", [])
    )
    for carpeta, modelo in pendientes:
        ruta = carpeta / modelo["archivo"]
        if not args.solo_verificar:
            if ruta.exists():
                try:
                    verificar(ruta, modelo["bytes"], modelo["sha256"])
                    print(f"ya verificado: {ruta.name}")
                    continue
                except SystemExit:
                    ruta.unlink()
            print(f"descargando {modelo['archivo']}")
            descargar(modelo["fuente"], ruta)
        if not ruta.exists():
            raise SystemExit(f"falta {ruta}")
        verificar(ruta, modelo["bytes"], modelo["sha256"])
        print(f"verificado: {ruta.name} ({modelo['bytes']} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
