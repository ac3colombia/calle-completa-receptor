"""Public landing page, security headers, and robots.txt."""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from receptor.main import crear_app
from tests.conftest import aceptar, subir

ENLACES_EXTERNOS = frozenset(
    {
        "https://callecompleta.ac3.org.co/",
        "https://www.ac3.org.co/quienes-somos/tratamiento-de-datos-personales/",
        "https://github.com/ac3colombia/calle-completa-receptor",
        "https://www.gnu.org/licenses/gpl-3.0.html",
    }
)
ENLACE_APP = "Sitio de la aplicación Calle Completa"
FRASE_SIN_VOZ = "Hoy el servidor no recibe notas de voz"
AVISO_PRUEBAS = "Servicio en pruebas. El texto legal definitivo aún no está aprobado."
LINEA_VERSION_TEXTO = "Versión del texto de aceptación"


def _cliente_con(entorno, **cambios):
    config = entorno["config"].__class__(**{**entorno["config"].__dict__, **cambios})
    app = crear_app(config)
    cliente = TestClient(app)
    cliente.entorno = entorno
    return cliente


def test_portada_sin_token(cliente):
    respuesta = cliente.get("/")
    assert respuesta.status_code == 200
    assert respuesta.headers["content-type"].startswith("text/html")
    assert "Receptor de Calle Completa" in respuesta.text
    assert ENLACE_APP in respuesta.text
    assert 'href="https://callecompleta.ac3.org.co/"' in respuesta.text
    assert "contacto@ac3.org.co" in respuesta.text
    assert "180" in respuesta.text
    assert "30" in respuesta.text


def test_portada_no_filtra_datos_guardados(cliente):
    aceptar(cliente)
    subida = subir(cliente)
    assert subida.status_code == 200, subida.text
    cuerpo = cliente.get("/").text
    assert "usuario-uno" not in cuerpo
    assert "101" not in cuerpo
    assert "4.65" not in cuerpo
    assert "-74.06" not in cuerpo


def test_portada_cabeceras_y_sin_cookie(cliente):
    respuesta = cliente.get("/")
    assert respuesta.status_code == 200
    assert respuesta.headers.get("content-security-policy") == "default-src 'self'"
    assert respuesta.headers.get("x-content-type-options") == "nosniff"
    assert respuesta.headers.get("referrer-policy") == "no-referrer"
    assert "set-cookie" not in {clave.lower() for clave in respuesta.headers}


def test_portada_audio_por_decidir(entorno):
    with _cliente_con(entorno, audio_modo="POR_DECIDIR") as cliente:
        assert FRASE_SIN_VOZ in cliente.get("/").text
    with _cliente_con(entorno, audio_modo="guardar") as cliente:
        assert FRASE_SIN_VOZ not in cliente.get("/").text


def test_portada_sin_aviso_ni_version_del_texto(entorno):
    # The public page must not show the draft notice or the acceptance-text version,
    # even when the server still has the draft environment value.
    for version_texto in ("borrador-por-decidir", "privacidad-2026-12", "v1"):
        with _cliente_con(entorno, texto_aceptacion_version=version_texto) as cliente:
            cuerpo = cliente.get("/").text
            assert AVISO_PRUEBAS not in cuerpo
            assert LINEA_VERSION_TEXTO not in cuerpo
            assert f"Versión del texto de aceptación: {version_texto}" not in cuerpo
            assert "Versión del servicio:" in cuerpo


def test_portada_sin_recursos_externos(cliente):
    html = cliente.get("/").text
    for src in re.findall(r"""\bsrc\s*=\s*["']([^"']+)["']""", html, flags=re.I):
        assert "http://" not in src
        assert "https://" not in src
    hrefs = re.findall(r"""\bhref\s*=\s*["']([^"']+)["']""", html, flags=re.I)
    externos = {href for href in hrefs if href.startswith("http://") or href.startswith("https://")}
    assert externos == ENLACES_EXTERNOS
    assert "/coordinacion" in hrefs
    assert "/estadisticas" in hrefs
    assert "/marca.css" in hrefs
    locales = [href for href in hrefs if href not in ENLACES_EXTERNOS]
    assert locales
    assert all(not href.startswith("http://") and not href.startswith("https://") for href in locales)


def test_robots_txt(cliente):
    respuesta = cliente.get("/robots.txt")
    assert respuesta.status_code == 200
    assert "Disallow: /coordinacion" in respuesta.text
    assert "Disallow: /v1/" in respuesta.text


def test_salud_y_coordinacion_siguen_igual(cliente):
    salud = cliente.get("/salud")
    assert salud.status_code == 200
    cuerpo = salud.json()
    assert cuerpo["estado"] == "ok"
    assert "espacio_usado_bytes" in cuerpo
    coordinacion = cliente.get("/coordinacion")
    assert coordinacion.status_code == 200
    assert "Coordinación" in coordinacion.text
    assert "Entrar con OpenStreetMap" in coordinacion.text
    assert ENLACE_APP in coordinacion.text
    assert 'href="https://callecompleta.ac3.org.co/"' in coordinacion.text
