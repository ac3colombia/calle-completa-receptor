"""Coordinator help page, visible help links, and AC3 brand assets."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

COLORES_MARCA = ("#001487", "#FF6B5D", "#000B45", "#EEF1FA", "#636B8F")
TEMAS_AYUDA = (
    "Qué es la coordinación",
    "El id OSM de la sesión",
    "Filtros de fecha",
    "Latitud y longitud: son filtros",
    "Filtro de estado",
    "Fotos",
    "Audios",
    "Trazas",
    "Estado procesado",
    "Revisión del difuminado",
    "ZIP para JOSM",
    "Mapillary",
    "Reporte del mapatón",
    "Estadísticas personales",
)


def _entrar_coord(cliente, codigo: str = "codigo-coord"):
    inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    return cliente.get(f"/coordinacion/retorno?code={codigo}&state={estado}", follow_redirects=False)


def test_ayuda_publica_explica_la_coordinacion(cliente):
    respuesta = cliente.get("/coordinacion/ayuda")
    assert respuesta.status_code == 200
    texto = respuesta.text
    assert "Ayuda de coordinación" in texto
    for tema in TEMAS_AYUDA:
        assert tema in texto
    assert "son filtros" in texto
    assert "no guardan una ubicación nueva" in texto
    assert "un período de fechas" in texto
    assert "de ese período" in texto
    assert "recorte de fechas" not in texto
    assert "ese recorte" not in texto
    assert "/coordinacion/reporte" in texto
    assert "Sitio de la aplicación Calle Completa" in texto
    assert 'href="https://callecompleta.ac3.org.co/"' in texto
    assert "usuario-uno" not in texto
    assert "set-cookie" not in {clave.lower() for clave in respuesta.headers}
    politica = respuesta.headers.get("content-security-policy", "")
    assert "default-src 'self'" in politica


def test_ayuda_con_sesion_muestra_id_osm(cliente):
    login = _entrar_coord(cliente)
    assert login.status_code == 302
    texto = cliente.get("/coordinacion/ayuda").text
    assert "Sesión actual: id OSM 303" in texto


def test_paginas_de_coordinacion_tienen_enlace_de_ayuda(cliente):
    entrada = cliente.get("/coordinacion")
    assert entrada.status_code == 200
    assert 'href="/coordinacion/ayuda"' in entrada.text
    assert "Ayuda de coordinación" in entrada.text
    login = _entrar_coord(cliente)
    assert login.status_code == 302
    lista = cliente.get("/coordinacion")
    assert lista.status_code == 200
    assert 'href="/coordinacion/ayuda"' in lista.text
    assert "Latitud mínima (filtro)" in lista.text
    reporte = cliente.get("/coordinacion/reporte")
    assert reporte.status_code == 200
    assert 'href="/coordinacion/ayuda"' in reporte.text


def test_marca_css_y_poppins_locales(cliente):
    hoja = cliente.get("/marca.css")
    assert hoja.status_code == 200
    assert hoja.headers["content-type"].startswith("text/css")
    css = hoja.text
    assert "Poppins" in css
    for color in COLORES_MARCA:
        assert color in css
    assert "#7ebc6f" not in css.lower()
    fuente = cliente.get("/fuentes/Poppins-Regular.ttf")
    assert fuente.status_code == 200
    assert fuente.content[:4] == b"\x00\x01\x00\x00" or fuente.headers["content-type"].startswith("font/")
    logo = cliente.get("/marca/AC3_logo-horizontal_color.svg")
    assert logo.status_code == 200
    assert b"<svg" in logo.content
    portada = cliente.get("/").text
    assert 'href="/marca.css"' in portada
    assert "Georgia" not in css


def test_favicon_y_errores_html_del_navegador(cliente):
    icono = cliente.get("/favicon.ico")
    assert icono.status_code == 200
    assert icono.headers["content-type"].startswith("image/png")
    html = {"Accept": "text/html"}
    faltante = cliente.get("/pagina-que-no-existe", headers=html)
    assert faltante.status_code == 404
    assert faltante.headers["content-type"].startswith("text/html")
    assert "marca.css" in faltante.text
    assert "AC3_logo-horizontal_color.svg" in faltante.text
    assert "Sitio de la aplicación Calle Completa" in faltante.text
    assert 'href="https://callecompleta.ac3.org.co/"' in faltante.text
    assert "Poppins" not in faltante.text or "marca.css" in faltante.text
    retorno = cliente.get("/coordinacion/retorno", headers=html)
    assert retorno.status_code == 400
    assert "El retorno de OpenStreetMap no es válido." in retorno.text
    assert "Ayuda de coordinación" in retorno.text
    foto = cliente.get("/coordinacion/fotos/1", headers=html)
    assert foto.status_code == 401
    assert "Debe entrar como coordinador." in foto.text
    api = cliente.get("/v1/aceptaciones/mia", headers=html)
    assert api.status_code == 401
    assert api.headers["content-type"].startswith("application/json")
    assert api.json()["detail"]
    salud = cliente.get("/salud", headers=html)
    assert salud.status_code == 200
    assert salud.json()["estado"] == "ok"


def test_paginas_usan_hoja_de_marca(cliente):
    for ruta in ("/", "/coordinacion", "/coordinacion/ayuda"):
        html = cliente.get(ruta).text
        assert 'href="/marca.css"' in html
        assert "viewport" in html
        for src in re.findall(r"""\bsrc\s*=\s*["']([^"']+)["']""", html, flags=re.I):
            assert not src.startswith("http://")
            assert not src.startswith("https://")
