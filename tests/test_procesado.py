"""Processed state, poor blur, undo, suppression modes, and retention deadlines."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from receptor.main import crear_app
from receptor.retencion import ejecutar
from tests.conftest import aceptar, aceptar_audio, auth, subir
from tests.test_audios import subir_audio


def _entrar_coord(cliente, codigo: str = "codigo-coord"):
    inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    return cliente.get(f"/coordinacion/retorno?code={codigo}&state={estado}", follow_redirects=False)


def _csrf(cliente) -> str:
    pagina = cliente.get("/coordinacion")
    import re

    hallado = re.search(r'name="csrf" value="([^"]+)"', pagina.text)
    assert hallado, pagina.text
    return hallado.group(1)


def _fila(cliente, sql: str, args=()):
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    fila = conexion.execute(sql, args).fetchone()
    conexion.close()
    return fila


def _iso(momento: datetime) -> str:
    return momento.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def test_marcar_foto_exige_difuminado_y_csrf(cliente):
    aceptar(cliente)
    foto_id = subir(cliente).json()["id"]
    _entrar_coord(cliente)
    csrf = _csrf(cliente)
    sin_csrf = cliente.post(
        f"/coordinacion/fotos/{foto_id}/procesar",
        data={"difuminado_ok": "si"},
        follow_redirects=False,
    )
    assert sin_csrf.status_code == 403
    sin_respuesta = cliente.post(
        f"/coordinacion/fotos/{foto_id}/procesar",
        data={"csrf": csrf},
        follow_redirects=False,
    )
    assert sin_respuesta.status_code == 400
    fila = _fila(cliente, "SELECT procesado_en FROM fotos WHERE id = ?", (foto_id,))
    assert fila["procesado_en"] is None


def test_abrir_foto_o_audio_no_cambia_estado(cliente, tmp_path):
    aceptar(cliente)
    aceptar_audio(cliente)
    foto_id = subir(cliente).json()["id"]
    audio_id = subir_audio(cliente, tmp_path=tmp_path).json()["id"]
    _entrar_coord(cliente)
    assert cliente.get(f"/coordinacion/fotos/{foto_id}").status_code == 200
    assert cliente.get(f"/coordinacion/fotos/{foto_id}/imagen").status_code == 200
    assert cliente.get(f"/coordinacion/audios/{audio_id}").status_code == 200
    assert cliente.get(f"/coordinacion/audios/{audio_id}/archivo").status_code == 200
    foto = _fila(cliente, "SELECT procesado_en FROM fotos WHERE id = ?", (foto_id,))
    audio = _fila(cliente, "SELECT procesado_en FROM audios WHERE id = ?", (audio_id,))
    assert foto["procesado_en"] is None
    assert audio["procesado_en"] is None


def test_procesado_permanece_a_29_dias_y_desaparece_a_31(cliente, tmp_path):
    aceptar(cliente)
    aceptar_audio(cliente)
    foto_id = subir(cliente).json()["id"]
    audio_id = subir_audio(cliente, tmp_path=tmp_path).json()["id"]
    _entrar_coord(cliente)
    csrf = _csrf(cliente)
    assert cliente.post(
        f"/coordinacion/fotos/{foto_id}/difuminado",
        data={"csrf": csrf, "difuminado_ok": "si"},
        follow_redirects=False,
    ).status_code == 303
    assert cliente.post(
        f"/coordinacion/fotos/{foto_id}/procesar",
        data={"csrf": csrf},
        follow_redirects=False,
    ).status_code == 303
    assert cliente.post(
        f"/coordinacion/audios/{audio_id}/procesar",
        data={"csrf": csrf},
        follow_redirects=False,
    ).status_code == 303
    foto = _fila(cliente, "SELECT ruta, procesado_en FROM fotos WHERE id = ?", (foto_id,))
    audio = _fila(cliente, "SELECT ruta, texto, procesado_en FROM audios WHERE id = ?", (audio_id,))
    marcado = datetime.now(timezone.utc)
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.execute(
        "UPDATE fotos SET procesado_en = ? WHERE id = ?",
        (_iso(marcado - timedelta(days=29)), foto_id),
    )
    conexion.execute(
        "UPDATE audios SET procesado_en = ?, texto = ? WHERE id = ?",
        (_iso(marcado - timedelta(days=29)), "texto de prueba", audio_id),
    )
    conexion.commit()
    conexion.close()
    ejecutar(cliente.entorno["config"], ahora=marcado)
    assert Path(foto["ruta"]).is_file()
    assert _fila(cliente, "SELECT id FROM fotos WHERE id = ?", (foto_id,)) is not None
    assert _fila(cliente, "SELECT id FROM audios WHERE id = ?", (audio_id,)) is not None

    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.execute(
        "UPDATE fotos SET procesado_en = ? WHERE id = ?",
        (_iso(marcado - timedelta(days=31)), foto_id),
    )
    conexion.execute(
        "UPDATE audios SET procesado_en = ? WHERE id = ?",
        (_iso(marcado - timedelta(days=31)), audio_id),
    )
    conexion.commit()
    conexion.close()
    ejecutar(cliente.entorno["config"], ahora=marcado)
    assert not Path(foto["ruta"]).exists()
    assert audio["ruta"] is None or not Path(audio["ruta"]).exists()
    assert _fila(cliente, "SELECT id FROM fotos WHERE id = ?", (foto_id,)) is None
    assert _fila(cliente, "SELECT id, texto FROM audios WHERE id = ?", (audio_id,)) is None


def test_pendiente_permanece_a_179_y_desaparece_a_181(cliente, tmp_path):
    aceptar(cliente)
    aceptar_audio(cliente)
    foto_id = subir(cliente).json()["id"]
    audio_id = subir_audio(cliente, tmp_path=tmp_path).json()["id"]
    foto = _fila(cliente, "SELECT ruta FROM fotos WHERE id = ?", (foto_id,))
    audio = _fila(cliente, "SELECT ruta FROM audios WHERE id = ?", (audio_id,))
    ahora = datetime.now(timezone.utc)
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.execute(
        "UPDATE fotos SET guardado_en = ? WHERE id = ?",
        (_iso(ahora - timedelta(days=179)), foto_id),
    )
    conexion.execute(
        "UPDATE audios SET guardado_en = ? WHERE id = ?",
        (_iso(ahora - timedelta(days=179)), audio_id),
    )
    conexion.commit()
    conexion.close()
    ejecutar(cliente.entorno["config"], ahora=ahora)
    assert Path(foto["ruta"]).is_file()
    assert _fila(cliente, "SELECT id FROM fotos WHERE id = ?", (foto_id,)) is not None
    assert _fila(cliente, "SELECT id FROM audios WHERE id = ?", (audio_id,)) is not None

    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.execute(
        "UPDATE fotos SET guardado_en = ? WHERE id = ?",
        (_iso(ahora - timedelta(days=181)), foto_id),
    )
    conexion.execute(
        "UPDATE audios SET guardado_en = ? WHERE id = ?",
        (_iso(ahora - timedelta(days=181)), audio_id),
    )
    conexion.commit()
    conexion.close()
    ejecutar(cliente.entorno["config"], ahora=ahora)
    assert not Path(foto["ruta"]).exists()
    if audio["ruta"]:
        assert not Path(audio["ruta"]).exists()
    assert _fila(cliente, "SELECT id FROM fotos WHERE id = ?", (foto_id,)) is None
    assert _fila(cliente, "SELECT id FROM audios WHERE id = ?", (audio_id,)) is None


def test_difuminado_no_borra_imagen_y_ruta_404(cliente):
    aceptar(cliente)
    foto_id = subir(cliente).json()["id"]
    ruta = Path(_fila(cliente, "SELECT ruta FROM fotos WHERE id = ?", (foto_id,))["ruta"])
    _entrar_coord(cliente)
    csrf = _csrf(cliente)
    respuesta = cliente.post(
        f"/coordinacion/fotos/{foto_id}/difuminado",
        data={"csrf": csrf, "difuminado_ok": "no"},
        follow_redirects=False,
    )
    assert respuesta.status_code == 303
    assert not ruta.exists()
    fila = _fila(cliente, "SELECT procesado_en, motivo_procesado, ruta FROM fotos WHERE id = ?", (foto_id,))
    assert fila["motivo_procesado"] == "difuminado_deficiente"
    assert fila["procesado_en"]
    imagen = cliente.get(f"/coordinacion/fotos/{foto_id}/imagen")
    assert imagen.status_code == 404
    vista = cliente.get(f"/coordinacion/fotos/{foto_id}")
    assert vista.status_code == 200
    assert "Deshacer" not in vista.text


def test_deshacer_vuelve_a_pendiente_y_no_aplica_a_motivos_cerrados(cliente):
    aceptar(cliente)
    foto_id = subir(cliente).json()["id"]
    _entrar_coord(cliente)
    csrf = _csrf(cliente)
    cliente.post(
        f"/coordinacion/fotos/{foto_id}/procesar",
        data={"csrf": csrf, "difuminado_ok": "si"},
        follow_redirects=False,
    )
    assert _fila(cliente, "SELECT procesado_en FROM fotos WHERE id = ?", (foto_id,))["procesado_en"]
    deshecho = cliente.post(
        f"/coordinacion/fotos/{foto_id}/deshacer",
        data={"csrf": csrf},
        follow_redirects=False,
    )
    assert deshecho.status_code == 303
    fila = _fila(cliente, "SELECT procesado_en, motivo_procesado FROM fotos WHERE id = ?", (foto_id,))
    assert fila["procesado_en"] is None
    assert fila["motivo_procesado"] is None

    otra = subir(cliente).json()["id"]
    cliente.post(
        f"/coordinacion/fotos/{otra}/difuminado",
        data={"csrf": csrf, "difuminado_ok": "no"},
        follow_redirects=False,
    )
    rechazo = cliente.post(
        f"/coordinacion/fotos/{otra}/deshacer",
        data={"csrf": csrf},
        follow_redirects=False,
    )
    assert rechazo.status_code == 400
    assert _fila(cliente, "SELECT motivo_procesado FROM fotos WHERE id = ?", (otra,))["motivo_procesado"] == "difuminado_deficiente"

    aceptar(cliente, token="token-usuario-dos")
    ajena = subir(cliente, token="token-usuario-dos").json()["id"]
    cliente.post(
        "/coordinacion/usuarios/procesar",
        data={"osm_id": "202", "confirmar": "si", "csrf": csrf},
        follow_redirects=False,
    )
    oculto = cliente.post(
        f"/coordinacion/fotos/{ajena}/deshacer",
        data={"csrf": csrf},
        follow_redirects=False,
    )
    assert oculto.status_code == 404
    assert _fila(cliente, "SELECT motivo_procesado FROM fotos WHERE id = ?", (ajena,))["motivo_procesado"] == "solicitud_titular"


def test_supresion_inmediata_borra_como_antes(cliente, tmp_path):
    aceptar_audio(cliente)
    subir(cliente)
    subir_audio(cliente, tmp_path=tmp_path)
    respuesta = cliente.delete("/v1/mis-datos", headers=auth())
    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["modo"] == "inmediata"
    assert cuerpo["fecha_borrado"]
    assert cuerpo["aceptaciones_revocadas"] is True
    assert list(Path(cliente.entorno["config"].ruta_fotos).glob("*")) == []
    assert list(Path(cliente.entorno["config"].ruta_audios).glob("*")) == []
    assert _fila(cliente, "SELECT COUNT(*) AS n FROM fotos")["n"] == 0
    assert _fila(cliente, "SELECT COUNT(*) AS n FROM audios")["n"] == 0


def test_supresion_procesado_oculta_y_borra_despues(entorno, tmp_path):
    config = entorno["config"].__class__(**{**entorno["config"].__dict__, "supresion_modo": "procesado"})
    app = crear_app(config)
    with TestClient(app) as cliente:
        cliente.entorno = entorno
        aceptar(cliente)
        aceptar_audio(cliente)
        foto_id = subir(cliente).json()["id"]
        audio_id = subir_audio(cliente, tmp_path=tmp_path).json()["id"]
        respuesta = cliente.delete("/v1/mis-datos", headers=auth())
        assert respuesta.status_code == 200
        cuerpo = respuesta.json()
        assert cuerpo["modo"] == "procesado"
        assert cuerpo["fecha_borrado"].endswith("Z")
        assert subir(cliente).status_code == 403
        _entrar_coord(cliente)
        lista = cliente.get("/coordinacion")
        assert f"/coordinacion/fotos/{foto_id}" not in lista.text
        assert f"/coordinacion/audios/{audio_id}" not in lista.text
        assert cliente.get(f"/coordinacion/fotos/{foto_id}").status_code == 404
        assert cliente.get(f"/coordinacion/audios/{audio_id}").status_code == 404
        zip_resp = cliente.get("/coordinacion/josm.zip")
        with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
            assert f"foto-{foto_id}.jpg" not in zf.namelist()
            assert f"id={foto_id}" not in zf.read("fotos.txt").decode()
            assert f"id={audio_id}" not in zf.read("audios.txt").decode()
        foto = _fila(cliente, "SELECT ruta, procesado_en, motivo_procesado FROM fotos WHERE id = ?", (foto_id,))
        assert foto["motivo_procesado"] == "solicitud_titular"
        assert Path(foto["ruta"]).is_file()
        ahora = datetime.now(timezone.utc)
        conexion = sqlite3.connect(config.ruta_sqlite)
        conexion.execute(
            "UPDATE fotos SET procesado_en = ? WHERE id = ?",
            (_iso(ahora - timedelta(days=31)), foto_id),
        )
        conexion.execute(
            "UPDATE audios SET procesado_en = ? WHERE id = ?",
            (_iso(ahora - timedelta(days=31)), audio_id),
        )
        conexion.commit()
        conexion.close()
        ejecutar(config, ahora=ahora)
        assert _fila(cliente, "SELECT id FROM fotos WHERE id = ?", (foto_id,)) is None
        assert _fila(cliente, "SELECT id FROM audios WHERE id = ?", (audio_id,)) is None
        aceptar(cliente)
        assert subir(cliente).status_code == 200


def test_rutas_de_borrado_directo_ya_no_existen(cliente):
    aceptar(cliente)
    foto_id = subir(cliente).json()["id"]
    _entrar_coord(cliente)
    csrf = _csrf(cliente)
    for ruta in (
        f"/coordinacion/fotos/{foto_id}/borrar",
        "/coordinacion/audios/1/borrar",
        "/coordinacion/usuarios/borrar",
    ):
        respuesta = cliente.post(ruta, data={"csrf": csrf}, follow_redirects=False)
        assert respuesta.status_code in {404, 405}


def test_lista_filtra_estado_y_marca_seleccion(cliente, tmp_path):
    aceptar(cliente)
    aceptar_audio(cliente)
    foto_id = subir(cliente).json()["id"]
    audio_id = subir_audio(cliente, tmp_path=tmp_path).json()["id"]
    _entrar_coord(cliente)
    csrf = _csrf(cliente)
    sin_blur = cliente.post(
        "/coordinacion/procesar-seleccion",
        data={"csrf": csrf, "foto_ids": str(foto_id)},
        follow_redirects=False,
    )
    assert sin_blur.status_code == 400
    cliente.post(
        f"/coordinacion/fotos/{foto_id}/difuminado",
        data={"csrf": csrf, "difuminado_ok": "si"},
        follow_redirects=False,
    )
    marcado = cliente.post(
        "/coordinacion/procesar-seleccion",
        data={"csrf": csrf, "foto_ids": str(foto_id), "audio_ids": str(audio_id)},
        follow_redirects=False,
    )
    assert marcado.status_code == 303
    pendientes = cliente.get("/coordinacion?estado=pendiente")
    procesados = cliente.get("/coordinacion?estado=procesado")
    assert f">{foto_id}<" not in pendientes.text
    assert f">{foto_id}<" in procesados.text
    assert f">{audio_id}<" in procesados.text


def test_guardar_transcribe_y_si_falla_deja_texto_vacio(entorno, tmp_path, monkeypatch):
    config = entorno["config"]
    monkeypatch.setattr("receptor.audios.transcribir", lambda _ruta: "anden roto")
    app = crear_app(config)
    with TestClient(app) as cliente:
        cliente.entorno = entorno
        aceptar_audio(cliente)
        audio_id = subir_audio(cliente, tmp_path=tmp_path).json()["id"]
        fila = _fila(cliente, "SELECT ruta, texto FROM audios WHERE id = ?", (audio_id,))
        assert fila["texto"] == "anden roto"
        assert Path(fila["ruta"]).is_file()

    from receptor.transcribir import ErrorTranscripcion

    def falla(_ruta):
        raise ErrorTranscripcion("fallo")

    monkeypatch.setattr("receptor.audios.transcribir", falla)
    app2 = crear_app(config)
    with TestClient(app2) as cliente:
        cliente.entorno = entorno
        aceptar_audio(cliente)
        audio_id = subir_audio(cliente, tmp_path=tmp_path).json()["id"]
        fila = _fila(cliente, "SELECT ruta, texto FROM audios WHERE id = ?", (audio_id,))
        assert fila["texto"] == ""
        assert Path(fila["ruta"]).is_file()


def test_retencion_sigue_si_falta_el_archivo(cliente):
    aceptar(cliente)
    foto_id = subir(cliente).json()["id"]
    ruta = Path(_fila(cliente, "SELECT ruta FROM fotos WHERE id = ?", (foto_id,))["ruta"])
    ruta.unlink()
    ahora = datetime.now(timezone.utc)
    conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
    conexion.execute(
        "UPDATE fotos SET procesado_en = ?, motivo_procesado = 'uso_terminado' WHERE id = ?",
        (_iso(ahora - timedelta(days=31)), foto_id),
    )
    conexion.commit()
    conexion.close()
    ejecutar(cliente.entorno["config"], ahora=ahora)
    assert _fila(cliente, "SELECT id FROM fotos WHERE id = ?", (foto_id,)) is None
