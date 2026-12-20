"""FastAPI application for calle-completa-receptor."""

from __future__ import annotations

import asyncio
import logging

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from receptor.aceptaciones import router as aceptaciones_router
from receptor.errores import manejar_http, manejar_inesperado, manejar_validacion
from receptor.audios import router as audios_router
from receptor.config import Config, cargar_config
from receptor.coordinacion import router as coordinacion_router
from receptor.db import espacio_usado_bytes, inicializar
from receptor.fotos import router as fotos_router
from receptor.identidad import CacheIdentidad
from receptor.limites import LimiteIP
from receptor.marca import router as marca_router
from receptor.portada import router as portada_router
from receptor.estadisticas import CSP_ESTADISTICAS
from receptor.estadisticas import router as estadisticas_router
from receptor.reporte import CSP_REPORTE
from receptor.reporte import router as reporte_router
from receptor.trazas import router as trazas_router
from receptor.versiones_bloqueadas import router as versiones_bloqueadas_router

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("receptor")


def crear_app(config: Config | None = None) -> FastAPI:
    config = config or cargar_config()
    if not config.usuarios_permitidos and not config.modo_abierto:
        raise RuntimeError(
            "USUARIOS_PERMITIDOS está vacía y MODO_ABIERTO no es verdadero. "
            "El servicio no arranca: una lista vacía ya no abre la API a cualquier "
            "usuario de OpenStreetMap. Indique los ids permitidos o ponga MODO_ABIERTO=true."
        )
    app = FastAPI(title="calle-completa-receptor", docs_url=None, redoc_url=None)
    app.state.config = config
    app.state.db = inicializar(config)
    app.state.cache_identidad = CacheIdentidad()
    app.state.limite_ip = LimiteIP()
    app.state.sesiones_coord = {}
    app.state.sesiones_estadisticas = {}
    app.state.oauth_estados = {}
    app.state.db_lock = asyncio.Lock()
    # Tests inject a fake uploader. Production builds the HTTP client on demand.
    app.state.subidor_mapillary = None

    @app.get("/salud")
    def salud() -> dict:
        return {
            "estado": "ok",
            "espacio_usado_bytes": espacio_usado_bytes(config),
        }

    app.include_router(portada_router)
    app.include_router(versiones_bloqueadas_router)
    app.include_router(marca_router)
    app.include_router(aceptaciones_router)
    app.include_router(fotos_router)
    app.include_router(audios_router)
    app.include_router(trazas_router)
    app.include_router(reporte_router)
    app.include_router(estadisticas_router)
    app.include_router(coordinacion_router)
    app.add_exception_handler(StarletteHTTPException, manejar_http)
    app.add_exception_handler(RequestValidationError, manejar_validacion)
    app.add_exception_handler(Exception, manejar_inesperado)

    @app.middleware("http")
    async def csp_coordinacion(request, call_next):
        respuesta = await call_next(request)
        ruta = request.url.path
        if ruta.startswith("/coordinacion/reporte"):
            respuesta.headers["Content-Security-Policy"] = CSP_REPORTE
        elif ruta.startswith("/coordinacion"):
            respuesta.headers["Content-Security-Policy"] = "default-src 'self'"
        elif ruta.startswith("/estadisticas"):
            respuesta.headers["Content-Security-Policy"] = CSP_ESTADISTICAS
            respuesta.headers["X-Content-Type-Options"] = "nosniff"
            respuesta.headers["Referrer-Policy"] = "no-referrer"
        if (
            ruta == "/"
            or ruta == "/portada.css"
            or ruta == "/marca.css"
            or ruta.startswith("/fuentes/")
            or ruta.startswith("/marca/")
            or ruta == "/favicon.ico"
        ):
            # Keep the coordination CSP, and add the extra public-page headers.
            respuesta.headers["Content-Security-Policy"] = "default-src 'self'"
            respuesta.headers["X-Content-Type-Options"] = "nosniff"
            respuesta.headers["Referrer-Policy"] = "no-referrer"
        return respuesta

    @app.middleware("http")
    async def serializar_sqlite(request, call_next):
        # One writer at a time on the shared SQLite connection.
        async with request.app.state.db_lock:
            return await call_next(request)

    return app


def _app_desde_entorno() -> FastAPI:
    return crear_app()


# Uvicorn entry point. Tests call crear_app() with an explicit config.
# Do not bind app = None: that name would hide module __getattr__ and uvicorn would load None.
_app_cargada = None


def __getattr__(nombre: str):
    global _app_cargada
    if nombre == "app":
        if _app_cargada is None:
            _app_cargada = _app_desde_entorno()
        return _app_cargada
    raise AttributeError(nombre)
