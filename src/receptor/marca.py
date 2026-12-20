"""Local AC3 brand assets: stylesheet, Poppins, and official logos."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from receptor.limites import comprobar_limite_ip

router = APIRouter()
_RAIZ = Path(__file__).resolve().parent / "plantillas"
_ARCHIVOS = {
    "marca.css": (_RAIZ / "marca.css", "text/css; charset=utf-8"),
    "fuentes/Poppins-Regular.ttf": (_RAIZ / "fuentes" / "Poppins-Regular.ttf", "font/ttf"),
    "fuentes/Poppins-Medium.ttf": (_RAIZ / "fuentes" / "Poppins-Medium.ttf", "font/ttf"),
    "fuentes/Poppins-SemiBold.ttf": (_RAIZ / "fuentes" / "Poppins-SemiBold.ttf", "font/ttf"),
    "fuentes/Poppins-Bold.ttf": (_RAIZ / "fuentes" / "Poppins-Bold.ttf", "font/ttf"),
    "marca/AC3_logo-horizontal_color.svg": (
        _RAIZ / "marca" / "AC3_logo-horizontal_color.svg",
        "image/svg+xml",
    ),
    "marca/AC3_logo-horizontal_negativo.svg": (
        _RAIZ / "marca" / "AC3_logo-horizontal_negativo.svg",
        "image/svg+xml",
    ),
    "marca/AC3_simbolo-simplificado_color.svg": (
        _RAIZ / "marca" / "AC3_simbolo-simplificado_color.svg",
        "image/svg+xml",
    ),
    "marca/AC3_favicon_32px.png": (_RAIZ / "marca" / "AC3_favicon_32px.png", "image/png"),
}


def _cabeceras_publicas(respuesta: Response) -> Response:
    respuesta.headers["Content-Security-Policy"] = "default-src 'self'"
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    respuesta.headers["Referrer-Policy"] = "no-referrer"
    return respuesta


def _servir(nombre: str) -> Response:
    item = _ARCHIVOS.get(nombre)
    if item is None:
        raise HTTPException(status_code=404, detail="No se encontró ese archivo.")
    ruta, tipo = item
    return _cabeceras_publicas(Response(content=ruta.read_bytes(), media_type=tipo))


@router.get("/marca.css")
def hoja_marca(request: Request):
    comprobar_limite_ip(request)
    return _servir("marca.css")


@router.get("/fuentes/{nombre}")
def fuente_marca(nombre: str, request: Request):
    comprobar_limite_ip(request)
    return _servir(f"fuentes/{nombre}")


@router.get("/marca/{nombre}")
def archivo_marca(nombre: str, request: Request):
    comprobar_limite_ip(request)
    return _servir(f"marca/{nombre}")


@router.get("/favicon.ico")
def favicon(request: Request):
    comprobar_limite_ip(request)
    return _servir("marca/AC3_favicon_32px.png")
