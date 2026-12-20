"""Coordinator cookie, CSRF, session, OAuth state, and backup rotation checks."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import tarfile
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


def test_respaldo_incluye_solo_aceptaciones(entorno, tmp_path):
    from receptor.db import inicializar

    datos = Path(entorno["config"].ruta_datos)
    conexion = inicializar(entorno["config"])
    conexion.execute(
        """
        INSERT INTO aceptaciones (
            osm_id, osm_usuario, fecha_utc, version_texto, version_app, revocada, autoriza_audio
        ) VALUES (101, 'usuario-uno', '2026-12-19T12:00:00Z', 'borrador-por-decidir', '1.0', 0, 1)
        """
    )
    foto = datos / "fotos" / "foto-respaldo.jpg"
    audio = datos / "audios" / "audio-respaldo.ogg"
    traza = datos / "trazas" / "traza-respaldo.gpx"
    foto.write_bytes(b"foto-no-debe-entrar")
    audio.write_bytes(b"audio-no-debe-entrar")
    traza.write_bytes(b"traza-no-debe-entrar")
    conexion.execute(
        """
        INSERT INTO fotos (
            osm_id, osm_usuario, ruta, lat, lon, fecha, tipo_pregunta, tipo_objeto,
            id_objeto, respuesta, regiones_difuminadas, guardado_en
        ) VALUES (101, 'usuario-uno', ?, 4.65, -74.06, '2026-12-18', 'superficie', 'way',
                  '123', 'pavimento', 1, '2026-12-19T12:00:00Z')
        """,
        (str(foto),),
    )
    conexion.execute(
        """
        INSERT INTO audios (
            osm_id, osm_usuario, ruta, texto, lat, lon, fecha, formato, duracion_segundos, guardado_en
        ) VALUES (101, 'usuario-uno', ?, 'texto de la nota', 4.65, -74.06, '2026-12-18',
                  'ogg', 1.0, '2026-12-19T12:00:00Z')
        """,
        (str(audio),),
    )
    conexion.execute(
        """
        INSERT INTO trazas (
            osm_id, osm_usuario, ruta, puntos, lat_min, lat_max, lon_min, lon_max,
            fecha, version_gpx, guardado_en
        ) VALUES (101, 'usuario-uno', ?, 2, 4.6, 4.7, -74.1, -74.0,
                  '2026-12-18', '1.1', '2026-12-19T12:00:00Z')
        """,
        (str(traza),),
    )
    conexion.commit()
    conexion.close()

    destino = tmp_path / "respaldos"
    destino.mkdir()
    clave = subprocess.run(["age-keygen"], check=True, capture_output=True, text=True)
    identidad = [linea for linea in clave.stdout.splitlines() if linea.startswith("AGE-SECRET-KEY-")][0]
    entorno_proc = os.environ.copy()
    entorno_proc.update(
        {
            "RUTA_DATOS": str(datos),
            "RESPALDO_DESTINO": str(destino),
            "RESPALDO_CLAVE": identidad,
        }
    )
    resultado = subprocess.run(
        ["sh", str(RAIZ / "scripts" / "respaldo.sh")],
        check=False,
        capture_output=True,
        text=True,
        env=entorno_proc,
    )
    assert resultado.returncode == 0, resultado.stderr
    archivos = list(destino.glob("respaldo-*.tar.age"))
    assert len(archivos) == 1
    tar_claro = tmp_path / "respaldo.tar"
    identidad_archivo = tmp_path / "identidad.txt"
    identidad_archivo.write_text(identidad + "\n", encoding="utf-8")
    subprocess.run(
        ["age", "--decrypt", "-i", str(identidad_archivo), "-o", str(tar_claro), str(archivos[0])],
        check=True,
        capture_output=True,
        text=True,
    )
    extraido = tmp_path / "extraido"
    extraido.mkdir()
    with tarfile.open(tar_claro) as archivo:
        nombres = archivo.getnames()
        archivo.extractall(extraido, filter="data")
    assert not any("foto" in nombre or "audio" in nombre or "traza" in nombre for nombre in nombres)
    assert not (extraido / "fotos").exists()
    assert not (extraido / "audios").exists()
    assert not (extraido / "trazas").exists()
    assert not list(extraido.rglob("*.jpg"))
    assert not list(extraido.rglob("*.ogg"))
    assert not list(extraido.rglob("*.gpx"))
    copia = extraido / "receptor.sqlite"
    assert copia.is_file()
    respaldo = sqlite3.connect(copia)
    tablas = {fila[0] for fila in respaldo.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "aceptaciones" in tablas
    assert "fotos" not in tablas
    assert "audios" not in tablas
    assert "trazas" not in tablas
    assert "auditoria" not in tablas
    fila = respaldo.execute("SELECT osm_id, osm_usuario, autoriza_audio FROM aceptaciones").fetchone()
    respaldo.close()
    assert fila == (101, "usuario-uno", 1)
    crudo = copia.read_bytes()
    assert b"foto-respaldo.jpg" not in crudo
    assert b"audio-respaldo.ogg" not in crudo
    assert b"traza-respaldo.gpx" not in crudo
    assert b"texto de la nota" not in crudo
    assert foto.is_file()
    assert audio.is_file()
    assert traza.is_file()

