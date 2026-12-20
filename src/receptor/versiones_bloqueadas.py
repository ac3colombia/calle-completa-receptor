"""Public banned-versions list in the format Calle Completa already reads."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

router = APIRouter()
# Empty while no Calle Completa version is blocked. Later lines follow the app parser:
# "<USER_AGENT>" or "<USER_AGENT>\t<reason>". Do not add comments: the app does not skip them.
_ARCHIVO = Path(__file__).resolve().parent / "banned_versions.txt"


@router.get("/banned_versions.txt")
def versiones_bloqueadas():
    contenido = _ARCHIVO.read_text(encoding="utf-8")
    return PlainTextResponse(contenido, media_type="text/plain; charset=utf-8")
