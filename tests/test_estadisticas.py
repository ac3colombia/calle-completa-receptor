"""Per-user mapping statistics: public JSON, OSM login, cache, and fake OSM only."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

from tests.conftest import auth
from tests.fake_osm import CHANGESET_AJENO, CHANGESET_CALLE


def _entrar_coord(cliente, codigo: str = "codigo-coord"):
    inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    return cliente.get(f"/coordinacion/retorno?code={codigo}&state={estado}", follow_redirects=False)


def _entrar_estadisticas(cliente, codigo: str = "codigo-usuario"):
    inicio = cliente.get("/estadisticas/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    return cliente.get(f"/coordinacion/retorno?code={codigo}&state={estado}", follow_redirects=False)


def test_api_publica_cuenta_solo_changesets_de_calle_completa(cliente):
    respuesta = cliente.get("/v1/estadisticas?user_id=101")
    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["user_id"] == 101
    assert cuerpo["changesets"] == 1
    assert cuerpo["changes"] == 4
    assert cuerpo["changes_count"] == 4
    assert cuerpo["quest_types"] == {"surface": 4}
    assert cuerpo["questTypes"] == {"surface": 4}
    assert cuerpo["rango"]["primera"].startswith("2026-12-18")
    assert cuerpo["rango"]["ultima"].startswith("2026-12-18")
    assert cuerpo["daysActive"] == 1
    estado = cliente.entorno["estado"]
    assert estado.llamadas_changesets == 1
    assert estado.llamadas_descarga_changeset == 0
    assert estado.consultas_changesets[0]["user"] == "101"
    assert all("CalleCompletaReceptor/" in ua for ua in estado.user_agents if ua)
    assert estado.metodos_changeset == ["GET"]


def test_api_publica_ignora_editor_ajeno_y_otro_usuario(cliente):
    propia = cliente.get("/v1/estadisticas?user_id=202")
    assert propia.status_code == 200
    cuerpo = propia.json()
    assert cuerpo["changesets"] == 0
    assert cuerpo["changes"] == 0
    assert cuerpo["quest_types"] == {}
    ajeno = cliente.get("/v1/estadisticas?user_id=101")
    assert ajeno.json()["changes"] == 4


def test_api_reconoce_hashtags_y_quest_type(cliente):
    cliente.entorno["estado"].changesets = [
        {
            "id": 9101,
            "created_at": "2026-12-18T15:00:00Z",
            "changes_count": 2,
            "created_count": 2,
            "modified_count": 0,
            "deleted_count": 0,
            "uid": 101,
            "user": "usuario-uno",
            "tags": {"created_by": "iD", "hashtags": "#CalleCompleta"},
        },
        {
            "id": 9102,
            "created_at": "2026-12-17T15:00:00Z",
            "changes_count": 3,
            "created_count": 1,
            "modified_count": 2,
            "deleted_count": 0,
            "uid": 101,
            "user": "usuario-uno",
            "tags": {"created_by": "iD", "CalleCompleta:quest_type": "sidewalk"},
        },
        CHANGESET_AJENO,
    ]
    cuerpo = cliente.get("/v1/estadisticas?user_id=101").json()
    assert cuerpo["changesets"] == 2
    assert cuerpo["changes"] == 5
    assert cuerpo["quest_types"]["sin_tipo"] == 2
    assert cuerpo["quest_types"]["sidewalk"] == 3
    assert cuerpo["days_active"] == 2


def test_api_filtra_rango_y_dias(cliente):
    cliente.entorno["estado"].changesets = [
        CHANGESET_CALLE,
        {
            **CHANGESET_CALLE,
            "id": 9003,
            "created_at": "2026-11-01T12:00:00Z",
            "changes_count": 7,
            "tags": {
                "created_by": "CalleCompleta 1.2",
                "CalleCompleta:quest_type": "surface",
            },
        },
        CHANGESET_AJENO,
    ]
    diciembre = cliente.get("/v1/estadisticas?user_id=101&desde=2026-12-01&hasta=2026-12-31")
    assert diciembre.status_code == 200
    assert diciembre.json()["changesets"] == 1
    assert diciembre.json()["changes"] == 4
    noviembre = cliente.get("/v1/estadisticas?user_id=101&desde=2026-11-01&hasta=2026-11-30")
    assert noviembre.json()["changes"] == 7
    mezcla = cliente.get("/v1/estadisticas?user_id=101&dias=7&desde=2026-12-01")
    assert mezcla.status_code == 400
    assert cliente.entorno["estado"].llamadas_changesets == 1


def test_api_mia_exige_token_y_devuelve_al_titular(cliente):
    sin_token = cliente.get("/v1/estadisticas/mia")
    assert sin_token.status_code == 401
    propia = cliente.get("/v1/estadisticas/mia", headers=auth())
    assert propia.status_code == 200
    assert propia.json()["user_id"] == 101
    assert propia.json()["changes"] == 4
    otra = cliente.get("/v1/estadisticas/mia", headers=auth("token-usuario-dos"))
    assert otra.json()["user_id"] == 202
    assert otra.json()["changesets"] == 0


def test_api_usa_cache_y_no_repite_osm(cliente):
    primera = cliente.get("/v1/estadisticas?user_id=101")
    assert primera.status_code == 200
    assert primera.json()["desde_cache"] is False
    segunda = cliente.get("/v1/estadisticas?user_id=101")
    assert segunda.json()["desde_cache"] is True
    assert segunda.json()["changes"] == 4
    assert cliente.entorno["estado"].llamadas_changesets == 1


def test_api_usa_cache_si_osm_falla(cliente):
    primera = cliente.get("/v1/estadisticas?user_id=101")
    assert primera.json()["changes"] == 4
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.execute("UPDATE estadisticas_usuario SET actualizado_en = '2020-01-01T00:00:00Z'")
    conexion.commit()
    conexion.close()
    cliente.entorno["estado"].fallar_changesets = True
    segunda = cliente.get("/v1/estadisticas?user_id=101")
    assert segunda.status_code == 200
    assert segunda.json()["changes"] == 4
    assert "último resumen guardado" in segunda.json()["aviso"]
    assert cliente.entorno["estado"].llamadas_changesets == 2


def test_api_usuario_desconocido_y_user_id_invalido(cliente):
    falta = cliente.get("/v1/estadisticas")
    assert falta.status_code == 400
    malo = cliente.get("/v1/estadisticas?user_id=abc")
    assert malo.status_code == 400
    nadie = cliente.get("/v1/estadisticas?user_id=999")
    assert nadie.status_code == 404


def test_pagina_pide_login_y_luego_muestra_el_mismo_resumen(cliente):
    entrada = cliente.get("/estadisticas")
    assert entrada.status_code == 200
    assert "Mis estadísticas" in entrada.text
    assert "Entrar con OpenStreetMap" in entrada.text
    assert 'href="/marca.css"' in entrada.text
    assert "AC3_logo-horizontal_color.svg" in entrada.text
    assert cliente.entorno["estado"].llamadas_changesets == 0

    login = _entrar_estadisticas(cliente, "codigo-usuario")
    assert login.status_code == 302
    assert login.headers["location"] == "/estadisticas"
    pagina = cliente.get("/estadisticas")
    assert pagina.status_code == 200
    texto = pagina.text
    assert "Id OSM: 101" in texto
    assert "Changesets: 1" in texto
    assert "Cambios: 4" in texto
    assert "surface: 4" in texto
    assert "usuario-uno" not in texto
    api = cliente.get("/v1/estadisticas?user_id=101").json()
    assert api["changesets"] == 1
    assert api["changes"] == 4
    assert cliente.entorno["estado"].llamadas_changesets == 1


def test_login_de_estadisticas_no_abre_coordinacion(cliente):
    login = _entrar_estadisticas(cliente, "codigo-ajeno")
    assert login.status_code == 302
    pagina = cliente.get("/estadisticas")
    assert pagina.status_code == 200
    assert "Id OSM: 404" in pagina.text
    rechazo = cliente.get("/coordinacion", follow_redirects=False)
    assert rechazo.status_code == 200
    assert "Entrar con OpenStreetMap" in rechazo.text
    reporte = cliente.get("/coordinacion/reporte", follow_redirects=False)
    assert reporte.status_code == 302


def test_coordinador_ve_reporte_y_sus_estadisticas(cliente):
    login = _entrar_coord(cliente)
    assert login.status_code == 302
    reporte = cliente.get("/coordinacion/reporte?fecha_desde=2026-12-18&fecha_hasta=2026-12-18")
    assert reporte.status_code == 200
    assert "Changesets: 1" in reporte.text
    assert "Cambios: 4" in reporte.text
    assert "surface: 4" in reporte.text
    stats = cliente.get("/estadisticas?desde=2026-12-18&hasta=2026-12-18")
    assert stats.status_code == 200
    assert "Id OSM: 303" in stats.text
    assert "Changesets: 0" in stats.text
    propia = cliente.get("/v1/estadisticas?user_id=101&desde=2026-12-18&hasta=2026-12-18")
    assert propia.json()["changesets"] == 1
    assert propia.json()["changes"] == 4
    lista = cliente.get("/coordinacion")
    assert "/estadisticas" in lista.text
    assert "/coordinacion/reporte" in lista.text


def test_reporte_cuenta_quest_type_sin_created_by(cliente):
    cliente.entorno["estado"].changesets = [
        {
            "id": 9201,
            "created_at": "2026-12-18T15:00:00Z",
            "changes_count": 1,
            "created_count": 1,
            "modified_count": 0,
            "deleted_count": 0,
            "uid": 101,
            "tags": {"created_by": "iD", "CalleCompleta:quest_type": "surface"},
        }
    ]
    _entrar_coord(cliente)
    pagina = cliente.get("/coordinacion/reporte?fecha_desde=2026-12-18&fecha_hasta=2026-12-18")
    assert "Changesets: 1" in pagina.text


def test_semana_actual_usa_changesets_recientes(cliente):
    hoy = datetime.now(timezone.utc).date()
    reciente = (hoy - timedelta(days=1)).isoformat()
    viejo = (hoy - timedelta(days=20)).isoformat()
    cliente.entorno["estado"].changesets = [
        {
            **CHANGESET_CALLE,
            "id": 9301,
            "created_at": f"{reciente}T10:00:00Z",
            "changes_count": 5,
        },
        {
            **CHANGESET_CALLE,
            "id": 9302,
            "created_at": f"{viejo}T10:00:00Z",
            "changes_count": 8,
        },
    ]
    cuerpo = cliente.get("/v1/estadisticas?user_id=101").json()
    assert cuerpo["changes"] == 13
    assert cuerpo["current_week_changes"] == 5
    assert reciente in cuerpo["activeDates"]
    dias = cliente.get("/v1/estadisticas?user_id=101&dias=7").json()
    assert dias["changes"] == 5
    assert dias["rango"]["dias"] == 7


CAMPOS_APP = {
    "questTypes",
    "countries",
    "countryRanks",
    "rank",
    "currentWeekRank",
    "currentWeekQuestTypes",
    "currentWeekCountries",
    "currentWeekCountryRanks",
    "daysActive",
    "activeDatesRange",
    "activeDates",
    "lastUpdate",
    "isAnalyzing",
}


def test_statistics_app_acepta_user_agent_calle_completa(cliente):
    hoy = datetime.now(timezone.utc).date().isoformat()
    cliente.entorno["estado"].changesets = [
        {**CHANGESET_CALLE, "created_at": f"{hoy}T15:00:00Z"},
        CHANGESET_AJENO,
    ]
    respuesta = cliente.get(
        "/statistics/?user_id=101",
        headers={"User-Agent": "CalleCompleta 62.1", "Accept": "application/json"},
    )
    assert respuesta.status_code == 200
    assert respuesta.headers["content-type"].startswith("application/json")
    cuerpo = respuesta.json()
    assert CAMPOS_APP <= set(cuerpo)
    assert cuerpo["questTypes"] == {"surface": 4}
    assert cuerpo["countries"] == {"CO": 4}
    assert cuerpo["countryRanks"] == {}
    assert cuerpo["rank"] == -1
    assert cuerpo["currentWeekRank"] == -1
    assert cuerpo["currentWeekQuestTypes"] == {"surface": 4}
    assert cuerpo["currentWeekCountries"] == {"CO": 4}
    assert cuerpo["currentWeekCountryRanks"] == {}
    assert cuerpo["daysActive"] == 1
    assert cuerpo["activeDatesRange"] == 100
    assert cuerpo["activeDates"] == [hoy]
    assert cuerpo["isAnalyzing"] is False
    datetime.fromisoformat(cuerpo["lastUpdate"])
    assert "user_id" not in cuerpo
    otra = cliente.get("/statistics?user_id=101", headers={"User-Agent": "CalleCompleta 1.0"})
    assert otra.status_code == 200
    assert otra.json()["questTypes"] == {"surface": 4}
    streetcomplete = cliente.get(
        "/statistics/?user_id=101",
        headers={"User-Agent": "StreetComplete 60.0"},
    )
    assert streetcomplete.status_code == 200


def test_statistics_app_sin_user_agent_streetcomplete(cliente):
    respuesta = cliente.get("/statistics/?user_id=101")
    assert respuesta.status_code == 200
    assert respuesta.json()["questTypes"]["surface"] == 4
    falta = cliente.get("/statistics/", headers={"Accept": "text/html"})
    assert falta.status_code == 400
    assert falta.headers["content-type"].startswith("application/json")
    v1 = cliente.get("/v1/estadisticas?user_id=101")
    assert v1.status_code == 200
    assert v1.json()["changes"] == 4


def test_statistics_app_si_osm_falla_sin_cache_no_pisa_el_perfil(cliente):
    cliente.entorno["estado"].fallar_changesets = True
    respuesta = cliente.get(
        "/statistics/?user_id=101",
        headers={"User-Agent": "CalleCompleta 62.1"},
    )
    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["isAnalyzing"] is True
    assert cuerpo["questTypes"] == {}
    assert cuerpo["countries"] == {}
    datetime.fromisoformat(cuerpo["lastUpdate"])
