"""Public landing page. No identity check and no stored personal data."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse, Response
from fastapi.templating import Jinja2Templates

from receptor.limites import comprobar_limite_ip

router = APIRouter()
_RAIZ = Path(__file__).resolve().parent
# Autoescape is on for HTML templates, same as the coordination pages.
plantillas = Jinja2Templates(directory=str(_RAIZ / "plantillas"))
plantillas.env.autoescape = True
_HOJA_ESTILOS = (_RAIZ / "plantillas" / "portada.css").read_bytes()


def _cabeceras_publicas(respuesta: Response) -> Response:
    respuesta.headers["Content-Security-Policy"] = "default-src 'self'"
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    respuesta.headers["Referrer-Policy"] = "no-referrer"
    return respuesta


@router.get("/")
def pagina_portada(request: Request):
    # Public page: apply the per-IP cap, skip OSM identity checks.
    comprobar_limite_ip(request)
    config = request.app.state.config
    respuesta = plantillas.TemplateResponse(
        request,
        "portada.html",
        {
            "version": config.version,
            "dias_tras_procesado": config.dias_tras_procesado,
            "retencion_maxima_dias": config.retencion_maxima_dias,
            "dias_supresion": config.dias_supresion,
            "supresion_modo": config.supresion_modo,
            "audio_modo": config.audio_modo,
            "temporales_habilitado": config.temporales_habilitado,
            "temporales_dias_vigencia": config.temporales_dias_vigencia,
            "temporales_dias_tras_cierre": config.temporales_dias_tras_cierre,
        },
    )
    return _cabeceras_publicas(respuesta)


@router.get("/portada.css")
def hoja_estilos_portada(request: Request):
    comprobar_limite_ip(request)
    respuesta = Response(content=_HOJA_ESTILOS, media_type="text/css; charset=utf-8")
    return _cabeceras_publicas(respuesta)


@router.get("/robots.txt")
def robots_txt():
    # Keep crawlers out of coordinator pages and the authenticated API.
    return PlainTextResponse(
        "User-agent: *\nDisallow: /coordinacion\nDisallow: /estadisticas\nDisallow: /statistics\nDisallow: /v1/\n",
        media_type="text/plain; charset=utf-8",
    )
