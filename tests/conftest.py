from __future__ import annotations

import io
import os
from pathlib import Path

import piexif
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from receptor.config import Config
from receptor.main import crear_app
from tests.fake_osm import EstadoFake, iniciar_fake

RAIZ = Path(__file__).resolve().parents[1]
MODELOS = RAIZ / "modelos"


def jpeg_minimo(con_gps: bool = False) -> bytes:
    imagen = Image.new("RGB", (48, 32), (30, 90, 160))
    buffer = io.BytesIO()
    if con_gps:
        exif = {
            "GPS": {
                piexif.GPSIFD.GPSLatitudeRef: "N",
                piexif.GPSIFD.GPSLatitude: ((4, 1), (36, 1), (0, 1)),
                piexif.GPSIFD.GPSLongitudeRef: "W",
                piexif.GPSIFD.GPSLongitude: ((74, 1), (4, 1), (0, 1)),
            }
        }
        imagen.save(buffer, format="JPEG", quality=85, exif=piexif.dump(exif))
    else:
        imagen.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    estado = EstadoFake()
    servidor, base = iniciar_fake(estado)
    datos = tmp_path / "datos"
    monkeypatch.setenv("VERSION", "0.1.0")
    monkeypatch.setenv("MAX_GB", "1")
    monkeypatch.setenv("MAX_FOTO_KB", "600")
    monkeypatch.setenv("MAX_FOTOS_DIA", "300")
    monkeypatch.setenv("MAX_AUDIO_KB", "500")
    monkeypatch.setenv("MAX_AUDIO_SEGUNDOS", "60")
    monkeypatch.setenv("MAX_AUDIOS_DIA", "100")
    monkeypatch.setenv("AUDIO_MODO", "guardar")
    monkeypatch.setenv("MAX_TRAZA_KB", "2048")
    monkeypatch.setenv("MAX_TRAZA_PUNTOS", "50000")
    monkeypatch.setenv("MAX_TRAZAS_DIA", "20")
    monkeypatch.setenv("LIMITE_IP_POR_MINUTO", "60")
    monkeypatch.setenv("DIAS_TRAS_PROCESADO", "30")
    monkeypatch.setenv("RETENCION_MAXIMA_DIAS", "180")
    monkeypatch.setenv("SUPRESION_MODO", "inmediata")
    monkeypatch.setenv("DIAS_SUPRESION", "30")
    monkeypatch.setenv("RUTA_DATOS", str(datos))
    monkeypatch.setenv("MODELOS_DIR", str(MODELOS))
    monkeypatch.setenv("OSM_API_BASE", base)
    monkeypatch.setenv("OSM_OAUTH_BASE", base)
    monkeypatch.setenv("OSM_OAUTH_CLIENT_ID", "cliente-prueba")
    monkeypatch.setenv("OSM_OAUTH_CLIENT_SECRET", "secreto-oauth-prueba")
    monkeypatch.setenv("OSM_OAUTH_REDIRECT_URI", "http://testserver/coordinacion/retorno")
    monkeypatch.setenv("COORDINADORES", "303")
    monkeypatch.setenv("COORDINACION_ABIERTA", "false")
    monkeypatch.setenv("SESION_COORD_SECRETO", "secreto-sesion-prueba")
    monkeypatch.setenv("COOKIE_COORD_SEGURA", "false")
    monkeypatch.setenv("TEXTO_ACEPTACION_VERSION", "borrador-por-decidir")
    monkeypatch.setenv("USUARIOS_PERMITIDOS", "")
    monkeypatch.setenv("MODO_ABIERTO", "true")
    monkeypatch.setenv("RESPALDO_CLAVE", "AGE-SECRET-KEY-PRUEBA-NO-REAL")
    config = Config(
        version="0.1.0",
        max_foto_kb=600,
        max_fotos_dia=300,
        max_audio_kb=500,
        max_audio_segundos=60,
        max_audios_dia=100,
        audio_modo="guardar",
        max_traza_kb=2048,
        max_traza_puntos=50000,
        max_trazas_dia=20,
        max_gb=1,
        usuarios_permitidos=frozenset(),
        modo_abierto=True,
        dias_tras_procesado=30,
        retencion_maxima_dias=180,
        supresion_modo="inmediata",
        dias_supresion=30,
        limite_ip_por_minuto=60,
        proxies_de_confianza=(),
        osm_api_base=base,
        osm_oauth_base=base,
        osm_oauth_client_id="cliente-prueba",
        osm_oauth_client_secret="secreto-oauth-prueba",
        osm_oauth_redirect_uri="http://testserver/coordinacion/retorno",
        coordinadores=frozenset({303}),
        coordinacion_abierta=False,
        sesion_coord_secreto="secreto-sesion-prueba",
        cookie_coord_segura=False,
        ruta_datos=str(datos),
        respaldo_destino=str(tmp_path / "respaldos"),
        respaldo_clave="AGE-SECRET-KEY-PRUEBA-NO-REAL",
        texto_aceptacion_version="borrador-por-decidir",
        modelos_dir=str(MODELOS),
        mapillary_usuario="",
        mapillary_token="",
        mapillary_organizacion="",
    )
    yield {"config": config, "estado": estado, "datos": datos, "base": base, "tmp": tmp_path}
    servidor.shutdown()
    servidor.server_close()


@pytest.fixture
def cliente(entorno):
    app = crear_app(entorno["config"])
    with TestClient(app) as client:
        client.entorno = entorno
        yield client


def auth(token: str = "token-secreto-ejemplo") -> dict:
    return {"Authorization": f"Bearer {token}"}


def aceptar(client: TestClient, token: str = "token-secreto-ejemplo", version_app: str = "1.0") -> None:
    respuesta = client.post(
        "/v1/aceptaciones",
        headers=auth(token),
        json={"version_texto": "borrador-por-decidir", "version_app": version_app},
    )
    assert respuesta.status_code == 200, respuesta.text


def subir(client: TestClient, token: str = "token-secreto-ejemplo", contenido: bytes | None = None, **extra):
    datos = {
        "lat": "4.65",
        "lon": "-74.06",
        "fecha": "2026-12-18",
        "tipo_pregunta": "superficie",
        "tipo_objeto": "way",
        "id_objeto": "123",
        "respuesta": "pavimento",
        "autoriza_guardar": "true",
        "direccion_camara": "90",
    }
    datos.update({k: str(v) for k, v in extra.items() if k != "archivo"})
    archivo = contenido if contenido is not None else jpeg_minimo()
    return client.post(
        "/v1/fotos",
        headers=auth(token),
        data=datos,
        files={"archivo": ("foto.jpg", archivo, "image/jpeg")},
    )


def aceptar_audio(client: TestClient, token: str = "token-secreto-ejemplo") -> None:
    respuesta = client.post(
        "/v1/aceptaciones",
        headers=auth(token),
        json={
            "version_texto": "borrador-por-decidir",
            "version_app": "1.0",
            "autoriza_audio": True,
        },
    )
    assert respuesta.status_code == 200, respuesta.text
