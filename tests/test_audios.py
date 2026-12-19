"""Voice-note upload: consent, content checks, caps, and quarantine cleanup."""

from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from receptor.config import cargar_config
from receptor.main import crear_app
from tests.conftest import aceptar, aceptar_audio, auth, jpeg_minimo


def _ffmpeg_audio(destino: Path, codec: str, segundos: float, extra: list[str] | None = None) -> bytes:
    comando = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={segundos}",
        "-c:a",
        codec,
    ]
    if extra:
        comando.extend(extra)
    comando.append(str(destino))
    subprocess.run(comando, check=True, capture_output=True, timeout=30)
    return destino.read_bytes()


def ogg_opus(tmp_path: Path, segundos: float = 1.0, nombre: str = "nota.ogg") -> bytes:
    return _ffmpeg_audio(tmp_path / nombre, "libopus", segundos)


def mp4_aac(tmp_path: Path, segundos: float = 1.0, nombre: str = "nota.m4a") -> bytes:
    return _ffmpeg_audio(tmp_path / nombre, "aac", segundos)


def ogg_vorbis(tmp_path: Path) -> bytes:
    return _ffmpeg_audio(tmp_path / "nota-vorbis.ogg", "libvorbis", 1.0)


def subir_audio(
    client: TestClient,
    token: str = "token-secreto-ejemplo",
    contenido: bytes | None = None,
    nombre: str = "nota.ogg",
    tipo: str = "application/octet-stream",
    tmp_path: Path | None = None,
    **extra,
):
    datos = {
        "lat": "4.65",
        "lon": "-74.06",
        "fecha": "2026-12-18",
        "autoriza_guardar": "true",
    }
    datos.update({k: str(v) for k, v in extra.items() if k != "archivo"})
    if contenido is None:
        assert tmp_path is not None
        contenido = ogg_opus(tmp_path)
    return client.post(
        "/v1/audios",
        headers=auth(token),
        data=datos,
        files={"archivo": (nombre, contenido, tipo)},
    )


def test_audio_sin_autoriza_audio_403(cliente, tmp_path):
    aceptar(cliente)
    respuesta = subir_audio(cliente, tmp_path=tmp_path)
    assert respuesta.status_code == 403
    assert list(Path(cliente.entorno["config"].ruta_audios).glob("*")) == []
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    assert conexion.execute("SELECT COUNT(*) FROM audios").fetchone()[0] == 0
    conexion.close()


def test_audio_formato_falso_400(cliente, tmp_path):
    aceptar_audio(cliente)
    jpeg = subir_audio(
        cliente,
        contenido=jpeg_minimo(),
        nombre="nota.ogg",
        tipo="audio/ogg",
    )
    assert jpeg.status_code == 400
    vorbis = subir_audio(cliente, contenido=ogg_vorbis(tmp_path), nombre="nota.ogg", tipo="audio/ogg")
    assert vorbis.status_code == 400
    assert list(Path(cliente.entorno["config"].ruta_cuarentena).glob("**/*")) == []
    assert list(Path(cliente.entorno["config"].ruta_audios).glob("*")) == []


def test_audio_tamano_o_duracion_rechazado(cliente, tmp_path, entorno):
    aceptar_audio(cliente)
    grande = ogg_opus(tmp_path) + b"\x00" * (501 * 1024)
    exceso_tamano = subir_audio(cliente, contenido=grande)
    assert exceso_tamano.status_code == 413

    # Keep the long clip under MAX_AUDIO_KB so the rejection is about duration.
    largo = _ffmpeg_audio(tmp_path / "largo.ogg", "libopus", 61.0, extra=["-b:a", "12k"])
    assert len(largo) <= 500 * 1024
    exceso_duracion = subir_audio(cliente, contenido=largo, nombre="parece-corto.ogg")
    assert exceso_duracion.status_code == 400
    assert "duración" in exceso_duracion.json()["detail"].lower()
    assert list(Path(entorno["config"].ruta_audios).glob("*")) == []


def test_audio_modo_por_decidir_rechaza(entorno, tmp_path):
    config = entorno["config"].__class__(**{**entorno["config"].__dict__, "audio_modo": "POR_DECIDIR"})
    app = crear_app(config)
    with TestClient(app) as cliente:
        aceptar_audio(cliente)
        respuesta = subir_audio(cliente, tmp_path=tmp_path)
        assert respuesta.status_code == 503
        detalle = respuesta.json()["detail"]
        assert "POR_DECIDIR" in detalle
        assert list(Path(config.ruta_audios).glob("*")) == []


def test_audio_modo_omitido_guarda_audio_y_transcripcion(entorno, tmp_path, monkeypatch):
    monkeypatch.delenv("AUDIO_MODO", raising=False)
    config = cargar_config()
    assert config.audio_modo == "guardar"
    monkeypatch.setattr("receptor.audios.transcribir", lambda _ruta: "anden angosto")
    app = crear_app(config)
    with TestClient(app) as cliente:
        aceptar_audio(cliente)
        respuesta = subir_audio(cliente, tmp_path=tmp_path)
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["modo"] == "guardar"
        assert respuesta.json()["texto"] == "anden angosto"
        conexion = sqlite3.connect(config.ruta_sqlite)
        conexion.row_factory = sqlite3.Row
        fila = conexion.execute("SELECT ruta, texto FROM audios").fetchone()
        conexion.close()
        assert Path(fila["ruta"]).is_file()
        assert fila["texto"] == "anden angosto"


def test_audio_modo_omitido_si_falla_transcripcion_deja_texto_vacio(entorno, tmp_path, monkeypatch):
    from receptor.transcribir import ErrorTranscripcion

    monkeypatch.delenv("AUDIO_MODO", raising=False)
    config = cargar_config()

    def falla(_ruta):
        raise ErrorTranscripcion("fallo de prueba")

    monkeypatch.setattr("receptor.audios.transcribir", falla)
    app = crear_app(config)
    with TestClient(app) as cliente:
        aceptar_audio(cliente)
        respuesta = subir_audio(cliente, tmp_path=tmp_path)
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["texto"] == ""
        conexion = sqlite3.connect(config.ruta_sqlite)
        conexion.row_factory = sqlite3.Row
        fila = conexion.execute("SELECT ruta, texto FROM audios").fetchone()
        conexion.close()
        assert Path(fila["ruta"]).is_file()
        assert fila["texto"] == ""
        assert list(Path(config.ruta_cuarentena).glob("**/*")) == []


def test_audio_ogg_y_mp4_se_guardan_sin_cuarentena(cliente, tmp_path):
    aceptar_audio(cliente)
    ogg = subir_audio(cliente, tmp_path=tmp_path, tipo_objeto="way", id_objeto="123")
    assert ogg.status_code == 200, ogg.text
    mp4 = subir_audio(
        cliente,
        contenido=mp4_aac(tmp_path),
        nombre="foto.jpg",
        tipo="image/jpeg",
    )
    assert mp4.status_code == 200, mp4.text
    assert list(Path(cliente.entorno["config"].ruta_cuarentena).glob("**/*")) == []
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    filas = conexion.execute("SELECT formato, ruta, duracion_segundos FROM audios ORDER BY id").fetchall()
    assert [fila["formato"] for fila in filas] == ["ogg", "mp4"]
    for fila in filas:
        assert Path(fila["ruta"]).is_file()
        assert fila["duracion_segundos"] > 0
        assert fila["duracion_segundos"] <= 60
    conexion.close()


def test_solo_texto_no_deja_audio_en_disco(entorno, tmp_path, monkeypatch):
    config = entorno["config"].__class__(**{**entorno["config"].__dict__, "audio_modo": "solo_texto"})
    monkeypatch.setattr("receptor.audios.transcribir", lambda _ruta: "anden estrecho")
    app = crear_app(config)
    with TestClient(app) as cliente:
        aceptar_audio(cliente)
        respuesta = subir_audio(cliente, tmp_path=tmp_path)
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["texto"] == "anden estrecho"
        assert list(Path(config.ruta_audios).glob("*")) == []
        assert list(Path(config.ruta_cuarentena).glob("**/*")) == []
        conexion = sqlite3.connect(config.ruta_sqlite)
        conexion.row_factory = sqlite3.Row
        fila = conexion.execute("SELECT ruta, texto FROM audios").fetchone()
        assert fila["ruta"] is None
        assert fila["texto"] == "anden estrecho"
        conexion.close()


def test_transcripcion_local_cpu(tmp_path):
    from receptor.transcribir import transcribir

    ruta = tmp_path / "muestra.ogg"
    ogg_opus(tmp_path, nombre="muestra.ogg")
    texto = transcribir(str(ruta))
    assert isinstance(texto, str)


def test_solo_texto_si_falla_no_queda_nada(entorno, tmp_path, monkeypatch):
    from receptor.transcribir import ErrorTranscripcion

    config = entorno["config"].__class__(**{**entorno["config"].__dict__, "audio_modo": "solo_texto"})

    def falla(_ruta):
        raise ErrorTranscripcion("fallo de prueba")

    monkeypatch.setattr("receptor.audios.transcribir", falla)
    app = crear_app(config)
    with TestClient(app) as cliente:
        aceptar_audio(cliente)
        respuesta = subir_audio(cliente, tmp_path=tmp_path)
        assert respuesta.status_code == 500
        assert list(Path(config.ruta_audios).glob("*")) == []
        assert list(Path(config.ruta_cuarentena).glob("**/*")) == []
        conexion = sqlite3.connect(config.ruta_sqlite)
        assert conexion.execute("SELECT COUNT(*) FROM audios").fetchone()[0] == 0
        conexion.close()
