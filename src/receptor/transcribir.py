"""Local CPU transcription with a pinned Whisper tiny model.

The model is downloaded at image build or setup, never during a request.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
from functools import lru_cache
from pathlib import Path

import numpy as np

log = logging.getLogger("receptor")

RAIZ = Path(__file__).resolve().parents[2]
MANIFIESTO = RAIZ / "modelos" / "manifiesto.json"
MODELO_DIR = "faster-whisper-tiny"


class ErrorTranscripcion(RuntimeError):
    """Raised when the local model cannot produce a transcript."""


def _sha256(ruta: Path) -> str:
    digest = hashlib.sha256()
    with ruta.open("rb") as fh:
        for bloque in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(bloque)
    return digest.hexdigest()


def _directorio_modelos() -> Path:
    return Path(os.environ.get("MODELOS_DIR", str(RAIZ / "modelos")))


def verificar_modelo(directorio: Path | None = None) -> Path:
    directorio = directorio or _directorio_modelos()
    manifiesto = json.loads(MANIFIESTO.read_text(encoding="utf-8"))
    modelo_dir = directorio / MODELO_DIR
    for modelo in manifiesto.get("transcripcion", []):
        ruta = modelo_dir / modelo["archivo"]
        if not ruta.is_file():
            raise ErrorTranscripcion(f"Falta el modelo de transcripción {modelo['archivo']}.")
        if ruta.stat().st_size != modelo["bytes"] or _sha256(ruta) != modelo["sha256"]:
            raise ErrorTranscripcion(
                f"El modelo de transcripción {modelo['archivo']} no coincide con el hash fijado."
            )
    return modelo_dir


@lru_cache(maxsize=1)
def _modelo():
    from faster_whisper import WhisperModel

    ruta = verificar_modelo()
    return WhisperModel(str(ruta), device="cpu", compute_type="int8")


def _pcm_16k(ruta_audio: str) -> np.ndarray:
    """Decode with ffmpeg so transcription does not depend on PyAV container quirks."""
    try:
        resultado = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-i",
                ruta_audio,
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "pipe:1",
            ],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ErrorTranscripcion("No se pudo transcribir el audio.") from exc
    if resultado.returncode != 0 or not resultado.stdout:
        raise ErrorTranscripcion("No se pudo transcribir el audio.")
    muestras = np.frombuffer(resultado.stdout, dtype=np.int16).astype(np.float32)
    return muestras / 32768.0


def transcribir(ruta_audio: str) -> str:
    """Return the transcript text. Raises ErrorTranscripcion on any failure."""
    try:
        modelo = _modelo()
        audio = _pcm_16k(ruta_audio)
        segmentos, _info = modelo.transcribe(audio, language="es", vad_filter=False)
        partes = [segmento.text.strip() for segmento in segmentos if segmento.text.strip()]
    except ErrorTranscripcion:
        raise
    except Exception as exc:
        log.warning("transcription_failed")
        raise ErrorTranscripcion("No se pudo transcribir el audio.") from exc
    return " ".join(partes).strip()
