"""Coordinator cookie, CSRF, session, OAuth state, and backup rotation checks."""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from receptor.main import crear_app
from tests.conftest import aceptar, subir

RAIZ = Path(__file__).resolve().parents[1]


def _entrar_coord(cliente, codigo: str):
    inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    return cliente.get(f"/coordinacion/retorno?code={codigo}&state={estado}", follow_redirects=False)


def test_cookie_coordinador_segura_y_ocho_horas(entorno):
    config = entorno["config"].__class__(
        **{**entorno["config"].__dict__, "cookie_coord_segura": True}
    )
    app = crear_app(config)
    with TestClient(app) as cliente:
        cliente.entorno = entorno
        login = _entrar_coord(cliente, "codigo-coord")
        assert login.status_code == 302
        cookie = login.headers.get("set-cookie", "")
        bajo = cookie.lower()
        assert "sesion_coord=" in bajo
        assert "secure" in bajo
        assert "httponly" in bajo
        assert "max-age=28800" in bajo


def test_salir_y_borrados_sin_csrf_rechazados(cliente):
    aceptar(cliente)
    foto_id = subir(cliente).json()["id"]
    login = _entrar_coord(cliente, "codigo-coord")
    assert login.status_code == 302

    salir_get = cliente.get("/coordinacion/salir", follow_redirects=False)
    assert salir_get.status_code in {403, 405}
    salir_post = cliente.post("/coordinacion/salir", follow_redirects=False)
    assert salir_post.status_code == 403

    procesar_foto = cliente.post(f"/coordinacion/fotos/{foto_id}/procesar", follow_redirects=False)
    assert procesar_foto.status_code == 403
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    fila = conexion.execute("SELECT procesado_en FROM fotos WHERE id = ?", (foto_id,)).fetchone()
    assert fila["procesado_en"] is None
    conexion.close()

    procesar_usuario = cliente.post(
        "/coordinacion/usuarios/procesar",
        data={"osm_id": "101", "confirmar": "si"},
        follow_redirects=False,
    )
    assert procesar_usuario.status_code == 403


def test_token_osm_ausente_de_sesion_coordinador(cliente):
    login = _entrar_coord(cliente, "codigo-coord")
    assert login.status_code == 302
    sesiones = cliente.app.state.sesiones_coord
    assert sesiones
    for sesion in sesiones.values():
        texto = str(sesion)
        assert "token-coordinador" not in texto
        assert "token" not in sesion


def test_oauth_estados_caducan_o_tienen_tope(entorno):
    config = entorno["config"].__class__(
        **{**entorno["config"].__dict__, "limite_ip_por_minuto": 1000}
    )
    app = crear_app(config)
    with TestClient(app) as cliente:
        estados = cliente.app.state.oauth_estados
        # Fill beyond a small cap. The store must drop or refuse unbounded growth.
        for _ in range(300):
            respuesta = cliente.get("/coordinacion/entrar", follow_redirects=False)
            assert respuesta.status_code == 302
        assert len(estados) <= 256

        estados.clear()
        inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
        estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
        valor = estados[estado]
        if isinstance(valor, (int, float)):
            estados[estado] = valor - 3600
        elif isinstance(valor, dict) and "creado" in valor:
            valor["creado"] = valor["creado"] - 3600
        retorno = cliente.get(
            f"/coordinacion/retorno?code=codigo-coord&state={estado}",
            follow_redirects=False,
        )
        assert retorno.status_code == 400


def test_respaldo_rota_copias_antiguas(entorno, tmp_path):
    destino = tmp_path / "respaldos"
    destino.mkdir()
    viejos = []
    ahora = time.time()
    for indice in range(4):
        ruta = destino / f"respaldo-2020010{indice}T000000Z.tar.age"
        ruta.write_bytes(b"copia-vieja")
        os.utime(ruta, (ahora - 1000 + indice, ahora - 1000 + indice))
        viejos.append(ruta)
    datos = Path(entorno["config"].ruta_datos)
    datos.mkdir(parents=True, exist_ok=True)
    (datos / "fotos").mkdir(exist_ok=True)
    entorno_proc = os.environ.copy()
    entorno_proc.update(
        {
            "RUTA_DATOS": str(datos),
            "RESPALDO_DESTINO": str(destino),
            "RESPALDO_CLAVE": "AGE-SECRET-KEY-PRUEBA-NO-REAL",
            "RESPALDO_CONSERVAR": "2",
        }
    )
    import subprocess

    clave = subprocess.run(["age-keygen"], check=True, capture_output=True, text=True)
    identidad = [linea for linea in clave.stdout.splitlines() if linea.startswith("AGE-SECRET-KEY-")][0]
    entorno_proc["RESPALDO_CLAVE"] = identidad
    resultado = subprocess.run(
        ["sh", str(RAIZ / "scripts" / "respaldo.sh")],
        check=False,
        capture_output=True,
        text=True,
        env=entorno_proc,
    )
    assert resultado.returncode == 0, resultado.stderr
    restantes = sorted(destino.glob("respaldo-*.tar.age"))
    assert len(restantes) == 2
    # The oldest copies must be gone; the newest kept copy is the one just written.
    assert not viejos[0].exists()
    assert not viejos[1].exists()
    assert any(ruta.name not in {viejo.name for viejo in viejos} for ruta in restantes)
