"""The OSM token must be documented and must not appear in logs or database rows."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from tests.conftest import aceptar, auth, subir

RAIZ = Path(__file__).resolve().parents[1]
TOKENS = (
    "token-secreto-ejemplo",
    "token-usuario-dos",
    "token-coordinador",
)


def _entrar_coord(cliente, codigo: str):
    inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    return cliente.get(f"/coordinacion/retorno?code={codigo}&state={estado}", follow_redirects=False)


def test_token_osm_documentado_y_ausente_de_logs_y_base(cliente, caplog):
    privacidad = (RAIZ / "PRIVACIDAD.md").read_text(encoding="utf-8")
    readme = (RAIZ / "README.md").read_text(encoding="utf-8")
    for texto in (privacidad, readme):
        bajo = texto.lower()
        assert "token" in bajo
        assert "puede editar" in bajo
        assert "identidad" in bajo
        assert "no lo guarda" in bajo
        assert "no lo registra" in bajo

    caplog.set_level("DEBUG")
    aceptar(cliente)
    aceptar(cliente, token="token-usuario-dos")
    assert subir(cliente).status_code == 200
    assert cliente.get("/v1/aceptaciones/mia", headers=auth()).status_code == 200
    login = _entrar_coord(cliente, "codigo-coord")
    assert login.status_code == 302

    for registro in caplog.records:
        mensaje = registro.getMessage()
        for token in TOKENS:
            assert token not in mensaje
            assert token not in str(registro.args)

    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    tablas = [
        fila[0]
        for fila in conexion.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    assert tablas
    for tabla in tablas:
        for fila in conexion.execute(f"SELECT * FROM {tabla}"):
            valores = " ".join("" if valor is None else str(valor) for valor in fila)
            for token in TOKENS:
                assert token not in valores
    conexion.close()

    bruto = Path(cliente.entorno["config"].ruta_sqlite).read_bytes()
    for token in TOKENS:
        assert token.encode() not in bruto
