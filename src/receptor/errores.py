"""HTML error pages for browsers. JSON API errors stay unchanged."""

from __future__ import annotations

from pathlib import Path

from fastapi import Request
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

plantillas = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "plantillas"))
plantillas.env.autoescape = True

_TITULOS = {
    400: "No se pudo completar la solicitud",
    401: "Hay que entrar",
    403: "No hay permiso",
    404: "No se encontró esa página",
    405: "Esa acción no está permitida",
    429: "Demasiadas peticiones",
    500: "El servicio no pudo responder",
    503: "El servicio no está disponible",
}


def quiere_html(request: Request) -> bool:
    ruta = request.url.path
    if (
        ruta.startswith("/v1")
        or ruta in {"/salud", "/robots.txt", "/banned_versions.txt", "/statistics", "/statistics/"}
    ):
        return False
    accept = request.headers.get("accept", "")
    return "text/html" in accept


def _mensaje(detalle) -> str:
    if isinstance(detalle, str) and detalle.strip():
        if detalle == "Not Found":
            return "Esa dirección no existe en este servicio."
        if detalle == "Method Not Allowed":
            return "Esa acción no está permitida en esta dirección."
        return detalle
    return "No se pudo mostrar esa página."


def pagina_error(request: Request, estado: int, detalle) -> Response:
    titulo = _TITULOS.get(estado, "No se pudo mostrar esa página")
    if request.url.path.startswith("/coordinacion"):
        volver_href = "/coordinacion"
        volver_texto = "Volver a coordinación"
    elif request.url.path.startswith("/estadisticas"):
        volver_href = "/estadisticas"
        volver_texto = "Volver a mis estadísticas"
    else:
        volver_href = "/"
        volver_texto = "Volver al inicio"
    respuesta = plantillas.TemplateResponse(
        request,
        "error.html",
        {
            "titulo": titulo,
            "mensaje": _mensaje(detalle),
            "volver_href": volver_href,
            "volver_texto": volver_texto,
        },
        status_code=estado,
    )
    respuesta.headers["Content-Security-Policy"] = "default-src 'self'"
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    respuesta.headers["Referrer-Policy"] = "no-referrer"
    return respuesta


async def manejar_http(request: Request, exc: StarletteHTTPException):
    if quiere_html(request):
        return pagina_error(request, exc.status_code, exc.detail)
    return await http_exception_handler(request, exc)


async def manejar_validacion(request: Request, exc: RequestValidationError):
    if quiere_html(request):
        return pagina_error(request, 400, "Los datos enviados no son válidos.")
    return await request_validation_exception_handler(request, exc)


async def manejar_inesperado(request: Request, exc: Exception):
    if quiere_html(request):
        return pagina_error(request, 500, "El servicio no pudo responder.")
    return JSONResponse({"detail": "Error interno."}, status_code=500)
