"""Mapathon report: coordinator session, overlays, cache, and fake OSM only."""

from __future__ import annotations

import sqlite3
from urllib.parse import parse_qs, urlparse

from tests.conftest import aceptar, auth
from tests.test_trazas import subir_traza


def _entrar_coord(cliente, codigo: str = "codigo-coord"):
    inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    return cliente.get(f"/coordinacion/retorno?code={codigo}&state={estado}", follow_redirects=False)


def _sembrar_foto(cliente, osm_id: int = 101) -> int:
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    cursor = conexion.execute(
        """
        INSERT INTO fotos (
            osm_id, osm_usuario, ruta, lat, lon, fecha, tipo_pregunta, tipo_objeto,
            id_objeto, respuesta, regiones_difuminadas, guardado_en
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            osm_id,
            "usuario-uno",
            "",
            4.65,
            -74.06,
            "2026-12-18",
            "superficie",
            "way",
            "123",
            "pavimento",
            0,
            "2026-12-18T15:00:00Z",
        ),
    )
    conexion.commit()
    foto_id = int(cursor.lastrowid)
    conexion.close()
    return foto_id


def _sembrar_audio(cliente, osm_id: int = 101) -> int:
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    cursor = conexion.execute(
        """
        INSERT INTO audios (
            osm_id, osm_usuario, ruta, texto, lat, lon, fecha, formato,
            duracion_segundos, guardado_en
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            osm_id,
            "usuario-uno",
            None,
            "anden estrecho",
            4.652,
            -74.062,
            "2026-12-18",
            "ogg",
            3.0,
            "2026-12-18T15:00:00Z",
        ),
    )
    conexion.commit()
    audio_id = int(cursor.lastrowid)
    conexion.close()
    return audio_id


def test_reporte_exige_sesion_de_coordinador(cliente):
    respuesta = cliente.get("/coordinacion/reporte", follow_redirects=False)
    assert respuesta.status_code == 302
    assert respuesta.headers["location"] == "/coordinacion"
    rechazo = _entrar_coord(cliente, "codigo-ajeno")
    assert rechazo.status_code == 403
    otra = cliente.get("/coordinacion/reporte", follow_redirects=False)
    assert otra.status_code == 302


def test_reporte_muestra_mapa_conteos_area_y_changesets(cliente):
    aceptar(cliente)
    foto_id = _sembrar_foto(cliente)
    traza_id = subir_traza(cliente, fecha="2026-12-18").json()["id"]
    audio_id = _sembrar_audio(cliente)
    login = _entrar_coord(cliente)
    assert login.status_code == 302
    lista = cliente.get("/coordinacion")
    assert "/coordinacion/reporte" in lista.text
    assert "/coordinacion/ayuda" in lista.text

    vacio = cliente.get("/coordinacion/reporte")
    assert vacio.status_code == 200
    assert "Reporte del mapatón" in vacio.text
    assert "Ver período" in vacio.text
    assert "Ver recorte" not in vacio.text
    assert 'href="/marca.css"' in vacio.text
    assert 'href="/coordinacion/ayuda"' in vacio.text
    assert cliente.entorno["estado"].llamadas_changesets == 0

    pagina = cliente.get("/coordinacion/reporte?fecha_desde=2026-12-18&fecha_hasta=2026-12-18")
    assert pagina.status_code == 200
    texto = pagina.text
    assert "Fotos: 1" in texto
    assert "Audios: 1" in texto
    assert "Trazas: 1" in texto
    assert "Conteos del período" in texto
    assert "este período" in texto
    assert "recorte" not in texto
    assert "aproximada" in texto
    assert "OpenStreetMap" in texto
    assert "contributors" in texto
    assert "tile.openstreetmap.org" in cliente.get("/coordinacion/reporte.js").text
    assert f'"id": {foto_id}' in texto or f'"id":{foto_id}' in texto
    assert f"/coordinacion/fotos/" in cliente.get("/coordinacion/reporte.js").text
    assert str(traza_id) in texto
    assert str(audio_id) in texto
    assert "Changesets: 1" in texto
    assert "Cambios: 4" in texto
    assert "surface: 4" in texto
    assert "usuario-uno" not in texto
    politica = pagina.headers.get("content-security-policy", "")
    assert "https://tile.openstreetmap.org" in politica
    estado = cliente.entorno["estado"]
    assert estado.llamadas_changesets == 1
    assert estado.llamadas_descarga_changeset == 1
    assert estado.metodos_changeset == ["GET", "GET"]
    assert all("CalleCompletaReceptor/" in ua for ua in estado.user_agents if ua)

    otra = cliente.get("/coordinacion/reporte?fecha_desde=2026-12-18&fecha_hasta=2026-12-18")
    assert otra.status_code == 200
    assert "copia guardada" in otra.text
    assert estado.llamadas_changesets == 1
    assert estado.llamadas_descarga_changeset == 1

    foto = cliente.get(f"/coordinacion/fotos/{foto_id}")
    assert foto.status_code == 200
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    fila = conexion.execute("SELECT procesado_en FROM fotos WHERE id = ?", (foto_id,)).fetchone()
    acciones = [item[0] for item in conexion.execute("SELECT accion FROM auditoria").fetchall()]
    conexion.close()
    assert fila["procesado_en"] is None
    assert "reporte_mapaton" in acciones


def test_reporte_filtra_fecha_y_oculta_solicitud_titular(cliente):
    aceptar(cliente)
    subir_traza(cliente, fecha="2026-12-18")
    subir_traza(cliente, fecha="2026-01-01")
    _entrar_coord(cliente)
    pagina = cliente.get("/coordinacion/reporte?fecha_desde=2026-12-01&fecha_hasta=2026-12-31")
    assert pagina.status_code == 200
    assert "Trazas: 1" in pagina.text
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.execute(
        "UPDATE trazas SET motivo_procesado = 'solicitud_titular', procesado_en = '2026-12-19T00:00:00Z'"
    )
    conexion.commit()
    conexion.close()
    oculta = cliente.get("/coordinacion/reporte?fecha_desde=2026-12-01&fecha_hasta=2026-12-31")
    assert "Trazas: 0" in oculta.text


def test_reporte_usa_cache_si_osm_falla(cliente):
    aceptar(cliente)
    _entrar_coord(cliente)
    primera = cliente.get("/coordinacion/reporte?fecha_desde=2026-12-18&fecha_hasta=2026-12-18")
    assert primera.status_code == 200
    assert "Changesets: 1" in primera.text
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.execute("UPDATE resumen_changesets SET actualizado_en = '2020-01-01T00:00:00Z'")
    conexion.commit()
    conexion.close()
    cliente.entorno["estado"].fallar_changesets = True
    segunda = cliente.get("/coordinacion/reporte?fecha_desde=2026-12-18&fecha_hasta=2026-12-18")
    assert segunda.status_code == 200
    assert "Changesets: 1" in segunda.text
    assert "último resumen guardado" in segunda.text
    assert cliente.entorno["estado"].llamadas_changesets == 2


def test_reporte_recorte_vacio_no_cuenta_changesets_de_otro_dia(cliente):
    _entrar_coord(cliente)
    pagina = cliente.get("/coordinacion/reporte?fecha_desde=2026-01-01&fecha_hasta=2026-01-01")
    assert pagina.status_code == 200
    assert "Trazas: 0" in pagina.text
    assert "Changesets: 0" in pagina.text
    assert "este período" in pagina.text
    assert "no hay área aproximada" in pagina.text
    tope = cliente.get("/coordinacion/reporte?fecha_desde=2026-01-01&fecha_hasta=2026-03-01")
    assert tope.status_code == 200
    assert "El período del mapatón admite como máximo 31 días." in tope.text
    assert "recorte" not in tope.text


def test_changeset_hashtags_sin_created_by_cuenta(cliente):
    cliente.entorno["estado"].changesets = [
        {
            "id": 9001,
            "created_at": "2026-12-18T15:00:00Z",
            "changes_count": 1,
            "created_count": 1,
            "modified_count": 0,
            "deleted_count": 0,
            "tags": {"created_by": "iD", "hashtags": "#CalleCompleta"},
        }
    ]
    _entrar_coord(cliente)
    pagina = cliente.get("/coordinacion/reporte?fecha_desde=2026-12-18&fecha_hasta=2026-12-18")
    assert "Changesets: 1" in pagina.text


def test_reporte_no_acepta_token_en_query(cliente):
    aceptar(cliente)
    _entrar_coord(cliente)
    pagina = cliente.get(
        "/coordinacion/reporte?fecha_desde=2026-12-18&fecha_hasta=2026-12-18&token=secreto"
    )
    assert pagina.status_code == 200
    assert "token-secreto-ejemplo" not in pagina.text
    assert "token-coordinador" not in pagina.text
    assert cliente.get("/v1/aceptaciones/mia", headers=auth()).status_code == 200
