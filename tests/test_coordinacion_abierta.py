"""Coordination stays on the allowlist unless COORDINACION_ABIERTA is true."""

from __future__ import annotations

from dataclasses import replace
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from receptor.main import crear_app


def _entrar(cliente, codigo: str | None):
    inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    if codigo is None:
        return cliente.get(f"/coordinacion/retorno?state={estado}", follow_redirects=False)
    return cliente.get(
        f"/coordinacion/retorno?code={codigo}&state={estado}",
        follow_redirects=False,
    )


def _cliente(entorno, **cambios):
    config = replace(entorno["config"], **cambios)
    app = crear_app(config)
    cliente = TestClient(app)
    cliente.entorno = entorno
    return cliente


def test_modo_cerrado_rechaza_id_fuera_de_lista(cliente):
    rechazo = _entrar(cliente, "codigo-ajeno")
    assert rechazo.status_code == 403
    pagina = cliente.get("/coordinacion")
    assert pagina.status_code == 200
    assert "Entrar con OpenStreetMap" in pagina.text


def test_lista_vacia_sigue_cerrada_si_el_flag_es_false(entorno):
    with _cliente(entorno, coordinadores=frozenset(), coordinacion_abierta=False) as cliente:
        rechazo = _entrar(cliente, "codigo-coord")
        assert rechazo.status_code == 403
        pagina = cliente.get("/coordinacion")
        assert "Entrar con OpenStreetMap" in pagina.text


def test_modo_abierto_acepta_id_autenticado_fuera_de_lista(entorno):
    with _cliente(entorno, coordinacion_abierta=True) as cliente:
        login = _entrar(cliente, "codigo-ajeno")
        assert login.status_code == 302
        pagina = cliente.get("/coordinacion")
        assert pagina.status_code == 200
        assert "Id OSM: 404" in pagina.text


def test_modo_abierto_rechaza_login_osm_ausente_o_invalido(entorno):
    with _cliente(entorno, coordinacion_abierta=True) as cliente:
        sin_sesion = cliente.get("/coordinacion")
        assert sin_sesion.status_code == 200
        assert "Entrar con OpenStreetMap" in sin_sesion.text
        assert "Id OSM:" not in sin_sesion.text

        sin_codigo = _entrar(cliente, None)
        assert sin_codigo.status_code in {400, 401}
        assert "Id OSM:" not in cliente.get("/coordinacion").text

        codigo_invalido = _entrar(cliente, "codigo-inexistente")
        assert codigo_invalido.status_code == 401
        pagina = cliente.get("/coordinacion")
        assert "Entrar con OpenStreetMap" in pagina.text
        assert "Id OSM:" not in pagina.text

        estado_invalido = cliente.get(
            "/coordinacion/retorno?code=codigo-ajeno&state=estado-falso",
            follow_redirects=False,
        )
        assert estado_invalido.status_code == 400
        assert "Id OSM:" not in cliente.get("/coordinacion").text


def test_modo_abierto_sigue_exigiendo_oauth_configurado(entorno):
    with _cliente(
        entorno,
        coordinacion_abierta=True,
        osm_oauth_client_id="",
        osm_oauth_redirect_uri="",
    ) as cliente:
        inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
        assert inicio.status_code == 503

    with _cliente(
        entorno,
        coordinacion_abierta=True,
        osm_oauth_client_id="cliente-prueba",
        osm_oauth_redirect_uri="",
    ) as cliente:
        inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
        assert inicio.status_code == 503
