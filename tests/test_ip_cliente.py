"""Per-IP counters must follow the real client only behind a trusted proxy."""

from __future__ import annotations

from fastapi.testclient import TestClient

from receptor.main import crear_app
from tests.conftest import auth


class ClienteDesde:
    """Force the ASGI peer address so tests can simulate a proxy or a direct client."""

    def __init__(self, app, host: str) -> None:
        self.app = app
        self.host = host

    async def __call__(self, scope, receive, send):
        if scope["type"] in {"http", "websocket"}:
            scope = dict(scope)
            scope["client"] = (self.host, 50000)
        await self.app(scope, receive, send)


def test_ip_real_detras_de_proxy_y_cabecera_forjada(entorno):
    config = entorno["config"]
    tope = config.__class__(
        **{
            **config.__dict__,
            "limite_ip_por_minuto": 2,
            "proxies_de_confianza": ("10.0.0.1",),
        }
    )
    app = crear_app(tope)
    with TestClient(ClienteDesde(app, "10.0.0.1")) as detras:
        uno = {"CF-Connecting-IP": "203.0.113.10"}
        dos = {"CF-Connecting-IP": "203.0.113.20"}
        assert detras.get("/v1/aceptaciones/mia", headers={**auth(), **uno}).status_code == 200
        assert detras.get("/v1/aceptaciones/mia", headers={**auth(), **uno}).status_code == 200
        assert detras.get("/v1/aceptaciones/mia", headers={**auth(), **uno}).status_code == 429
        # A second client behind the same proxy must have its own counter.
        assert detras.get("/v1/aceptaciones/mia", headers={**auth(), **dos}).status_code == 200
        assert detras.get("/v1/aceptaciones/mia", headers={**auth(), **dos}).status_code == 200
        assert detras.get("/v1/aceptaciones/mia", headers={**auth(), **dos}).status_code == 429

    fuera = config.__class__(
        **{
            **config.__dict__,
            "limite_ip_por_minuto": 2,
            "proxies_de_confianza": ("10.0.0.1",),
        }
    )
    app_fuera = crear_app(fuera)
    with TestClient(ClienteDesde(app_fuera, "198.51.100.9")) as directo:
        # Forged headers from a peer that is not a trusted proxy must be ignored.
        primero = directo.get(
            "/v1/aceptaciones/mia",
            headers={**auth(), "CF-Connecting-IP": "203.0.113.50"},
        )
        segundo = directo.get(
            "/v1/aceptaciones/mia",
            headers={**auth(), "CF-Connecting-IP": "203.0.113.51"},
        )
        tercero = directo.get(
            "/v1/aceptaciones/mia",
            headers={**auth(), "X-Forwarded-For": "203.0.113.52"},
        )
        assert primero.status_code == 200
        assert segundo.status_code == 200
        assert tercero.status_code == 429
