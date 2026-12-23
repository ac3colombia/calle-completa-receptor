"""Emergency temporary points: disabled routes, review, public GeoJSON, retention."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import piexif
from fastapi.testclient import TestClient

from receptor.difuminar import ErrorDifuminado
from receptor.main import crear_app
from receptor.retencion import ejecutar
from tests.conftest import aceptar, auth, jpeg_minimo

TIPOS = (
    ("escombros", "Escombros"),
    ("refugio_temporal", "Refugio temporal"),
    ("punto_acopio", "Punto de acopio"),
    ("pmu", "PMU"),
    ("punto_agua", "Punto de agua"),
    ("salud_temporal", "Atención de salud temporal"),
    ("cierre_via", "Cierre de vía"),
)
TIPOS_TEXTO = (
    "escombros:Escombros,refugio_temporal:Refugio temporal,punto_acopio:Punto de acopio,"
    "pmu:PMU,punto_agua:Punto de agua,salud_temporal:Atención de salud temporal,"
    "cierre_via:Cierre de vía"
)
HORA = "2026-11-03T18:47:29Z"


def _entrar(cliente, codigo: str = "codigo-coord"):
    inicio = cliente.get("/coordinacion/entrar", follow_redirects=False)
    assert inicio.status_code == 302
    estado = parse_qs(urlparse(inicio.headers["location"]).query)["state"][0]
    return cliente.get(f"/coordinacion/retorno?code={codigo}&state={estado}", follow_redirects=False)


def _csrf(cliente) -> str:
    pagina = cliente.get("/coordinacion/temporales")
    assert pagina.status_code == 200, pagina.text
    import re

    hallado = re.search(r'name="csrf" value="([^"]+)"', pagina.text)
    assert hallado, pagina.text
    return hallado.group(1)


def _config(entorno, **cambios):
    base = {
        "temporales_habilitado": True,
        "temporales_tipos": TIPOS,
        "temporales_quien_envia": "coordinadores",
        "coordinadores": frozenset({303}),
    }
    base.update(cambios)
    return replace(entorno["config"], **base)


def _cliente(entorno, **cambios):
    app = crear_app(_config(entorno, **cambios))
    cliente = TestClient(app)
    cliente.entorno = entorno
    cliente.entorno = {**entorno, "config": app.state.config}
    return cliente


def _abrir(cliente, clave="sismo-prueba", nombre="Sismo de prueba"):
    _entrar(cliente)
    csrf = _csrf(cliente)
    respuesta = cliente.post(
        "/coordinacion/temporales/abrir",
        data={"csrf": csrf, "nombre": nombre, "clave": clave},
        follow_redirects=False,
    )
    assert respuesta.status_code == 303, respuesta.text
    return csrf


def _enviar(cliente, token="token-coordinador", **extra):
    datos = {
        "tipo": "escombros",
        "lat": "4.651234",
        "lon": "-74.068765",
        "fecha_observacion": HORA,
        "nota": "Monton junto al anden",
    }
    datos.update({k: str(v) for k, v in extra.items() if k != "foto"})
    archivos = None
    if extra.get("foto") is not None:
        archivos = {"foto": ("punto.jpg", extra["foto"], "image/jpeg")}
    return cliente.post("/v1/temporales", headers=auth(token), data=datos, files=archivos)


def _fila(config, sql, args=()):
    conexion = sqlite3.connect(config.ruta_sqlite)
    conexion.row_factory = sqlite3.Row
    fila = conexion.execute(sql, args).fetchone()
    conexion.close()
    return fila


def _publicar(cliente, csrf, temporal_id, tipo="escombros", foto=False):
    datos = {"csrf": csrf, "nota_sin_personas": "si"}
    if foto:
        datos["difuminado_ok"] = "si"
    if tipo == "refugio_temporal":
        datos["no_es_albergue"] = "si"
    return cliente.post(
        f"/coordinacion/temporales/{temporal_id}/publicar",
        data=datos,
        follow_redirects=False,
    )


def test_modulo_apagado_rutas_nuevas_404(cliente):
    assert cliente.get("/temporales/sismo-prueba.geojson").status_code == 404
    assert cliente.post("/v1/temporales", headers=auth()).status_code == 404
    assert cliente.get("/coordinacion/temporales").status_code == 404
    assert cliente.get("/temporales/sismo-prueba/fotos/abc.jpg").status_code == 404
    assert "Puntos temporales" not in cliente.get("/").text
    assert "Puntos temporales" not in cliente.get("/coordinacion/ayuda").text
    salud = cliente.get("/salud")
    assert salud.status_code == 200


def test_arranque_tipos_vacios_y_permitidos_con_modo_abierto(entorno):
    try:
        crear_app(_config(entorno, temporales_tipos=()))
        raise AssertionError("debio fallar")
    except RuntimeError as exc:
        assert "TEMPORALES_TIPOS" in str(exc)
    try:
        crear_app(
            _config(
                entorno,
                temporales_quien_envia="permitidos",
                modo_abierto=True,
                usuarios_permitidos=frozenset({101}),
            )
        )
        raise AssertionError("debio fallar")
    except RuntimeError as exc:
        assert "MODO_ABIERTO" in str(exc)


def test_abrir_cerrar_solo_coordinadores(entorno):
    with _cliente(entorno, coordinacion_abierta=True) as cliente:
        rechazo = _entrar(cliente, "codigo-ajeno")
        assert rechazo.status_code == 302
        assert cliente.get("/coordinacion/temporales").status_code == 403
        assert cliente.post(
            "/coordinacion/temporales/abrir",
            data={"nombre": "X", "clave": "x"},
        ).status_code == 403
    with _cliente(entorno) as cliente:
        _entrar(cliente)
        sin = cliente.post(
            "/coordinacion/temporales/abrir",
            data={"nombre": "Sismo", "clave": "sismo-prueba"},
            follow_redirects=False,
        )
        assert sin.status_code in {400, 403}
        csrf = _csrf(cliente)
        primera = cliente.post(
            "/coordinacion/temporales/abrir",
            data={"csrf": csrf, "nombre": "Sismo", "clave": "sismo-prueba"},
            follow_redirects=False,
        )
        assert primera.status_code == 303
        segunda = cliente.post(
            "/coordinacion/temporales/abrir",
            data={"csrf": csrf, "nombre": "Otra", "clave": "otra-clave"},
            follow_redirects=False,
        )
        assert segunda.status_code == 409


def test_lista_vacia_sesion_coordinacion_gestiona_temporales(entorno):
    with _cliente(
        entorno,
        coordinadores=frozenset(),
        coordinacion_abierta=True,
    ) as cliente:
        login = _entrar(cliente, "codigo-ajeno")
        assert login.status_code == 302
        pagina = cliente.get("/coordinacion/temporales")
        assert pagina.status_code == 200, pagina.text
        csrf = _csrf(cliente)
        abrir = cliente.post(
            "/coordinacion/temporales/abrir",
            data={"csrf": csrf, "nombre": "Sismo lista vacia", "clave": "sismo-lista-vacia"},
            follow_redirects=False,
        )
        assert abrir.status_code == 303, abrir.text
        geo = cliente.get("/temporales/sismo-lista-vacia.geojson")
        assert geo.status_code == 200, geo.text
        assert geo.json()["features"] == []
        archivo = cliente.post(
            "/coordinacion/temporales/archivo",
            data={"csrf": csrf},
            follow_redirects=False,
        )
        assert archivo.status_code == 200, archivo.text
        cierre = cliente.post(
            "/coordinacion/temporales/cerrar",
            data={"csrf": csrf, "clave": "sismo-lista-vacia"},
            follow_redirects=False,
        )
        assert cierre.status_code == 303, cierre.text


def test_lista_con_ids_sigue_403_fuera_de_lista(entorno):
    with _cliente(entorno, coordinacion_abierta=True) as cliente:
        login = _entrar(cliente, "codigo-ajeno")
        assert login.status_code == 302
        assert cliente.get("/coordinacion").status_code == 200
        assert cliente.get("/coordinacion/temporales").status_code == 403
        abrir = cliente.post(
            "/coordinacion/temporales/abrir",
            data={"nombre": "Sismo", "clave": "sismo-prueba"},
            follow_redirects=False,
        )
        assert abrir.status_code == 403
        assert cliente.get("/temporales/sismo-prueba.geojson").status_code == 404


def test_envio_sin_emergencia_409(entorno):
    with _cliente(entorno) as cliente:
        _entrar(cliente)
        assert _enviar(cliente).status_code == 409


def test_envio_reglas(entorno):
    with _cliente(entorno) as cliente:
        _abrir(cliente)
        nadie = _enviar(cliente, token="token-secreto-ejemplo")
        assert nadie.status_code == 403
        malo = _enviar(cliente, tipo="building")
        assert malo.status_code == 422
        nota_larga = _enviar(cliente, nota="x" * 201)
        assert nota_larga.status_code == 400
        nota_control = _enviar(cliente, nota="hola\nmundo")
        assert nota_control.status_code == 400
        ok = _enviar(cliente)
        assert ok.status_code == 201, ok.text
        assert ok.json()["estado"] == "pendiente"
        assert ok.json()["id_publico"]


def test_envio_permitidos(entorno):
    with _cliente(
        entorno,
        temporales_quien_envia="permitidos",
        modo_abierto=False,
        usuarios_permitidos=frozenset({101, 303}),
    ) as cliente:
        _abrir(cliente)
        assert _enviar(cliente, token="token-secreto-ejemplo").status_code == 201
        assert _enviar(cliente, token="token-usuario-dos").status_code == 403


def test_foto_exige_autorizacion_y_aceptacion(entorno, monkeypatch):
    llamadas = {"n": 0}

    def doble(entrada, salida):
        llamadas["n"] += 1
        Path(salida).write_bytes(Path(entrada).read_bytes())
        return {"caras": 0, "placas": 1, "total": 1}

    monkeypatch.setattr("receptor.temporales.difuminar", doble)
    with _cliente(entorno) as cliente:
        _abrir(cliente)
        sin_auth = _enviar(cliente, foto=jpeg_minimo(con_gps=True))
        assert sin_auth.status_code == 400
        sin_aceptar = _enviar(cliente, foto=jpeg_minimo(con_gps=True), autoriza_guardar="true")
        assert sin_aceptar.status_code == 403
        aceptar(cliente, token="token-coordinador")
        ok = _enviar(cliente, foto=jpeg_minimo(con_gps=True), autoriza_guardar="true")
        assert ok.status_code == 201, ok.text
        assert llamadas["n"] == 1
        fila = _fila(cliente.entorno["config"], "SELECT * FROM temporales")
        guardada = Path(fila["foto_ruta"])
        assert guardada.is_file()
        exif = piexif.load(str(guardada))
        assert exif.get("GPS") in ({}, None) or not exif["GPS"]
        assert int(fila["regiones_difuminadas"]) == 1


def test_difuminado_falla_no_guarda_punto(entorno, monkeypatch):
    def falla(*_a, **_k):
        raise ErrorDifuminado("fallo")

    monkeypatch.setattr("receptor.temporales.difuminar", falla)
    with _cliente(entorno) as cliente:
        _abrir(cliente)
        aceptar(cliente, token="token-coordinador")
        respuesta = _enviar(cliente, foto=jpeg_minimo(), autoriza_guardar="true")
        assert respuesta.status_code == 500
        assert _fila(cliente.entorno["config"], "SELECT COUNT(*) AS n FROM temporales")["n"] == 0


def test_tope_diario(entorno):
    with _cliente(entorno, max_temporales_dia=1) as cliente:
        _abrir(cliente)
        assert _enviar(cliente).status_code == 201
        assert _enviar(cliente).status_code == 429


def test_geojson_publicacion_fuga_y_posiciones(entorno):
    with _cliente(entorno) as cliente:
        csrf = _abrir(cliente)
        assert _enviar(cliente).status_code == 201
        pendiente = cliente.get("/temporales/sismo-prueba.geojson")
        assert pendiente.status_code == 200
        assert pendiente.json()["features"] == []
        conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
        # Keep the internal id out of dates and coordinates in the leak check.
        conexion.execute("UPDATE temporales SET id = 41")
        conexion.commit()
        conexion.close()
        fila = _fila(cliente.entorno["config"], "SELECT * FROM temporales")
        interno = int(fila["id"])
        ruta = fila["foto_ruta"]
        sin_casilla = cliente.post(
            f"/coordinacion/temporales/{interno}/publicar",
            data={"csrf": csrf},
            follow_redirects=False,
        )
        assert sin_casilla.status_code == 400
        publicado = cliente.post(
            f"/coordinacion/temporales/{interno}/publicar",
            data={"csrf": csrf, "nota_sin_personas": "si"},
            follow_redirects=False,
        )
        assert publicado.status_code == 303
        geo = cliente.get("/temporales/sismo-prueba.geojson")
        assert geo.status_code == 200
        assert geo.headers["content-type"].startswith("application/geo+json")
        assert geo.headers["access-control-allow-origin"] == "*"
        assert geo.headers["cache-control"] == "public, max-age=60"
        assert geo.headers["x-content-type-options"] == "nosniff"
        opciones = cliente.options("/temporales/sismo-prueba.geojson")
        assert opciones.status_code == 204
        assert opciones.headers["access-control-allow-origin"] == "*"
        salud = cliente.get("/salud")
        assert "access-control-allow-origin" not in {k.lower() for k in salud.headers}
        texto = geo.text
        cuerpo = geo.json()
        assert cuerpo["fuente"] == "Calle Completa, AC3"
        assert cuerpo["emergencia"] == "Sismo de prueba"
        props = cuerpo["features"][0]["properties"]
        assert set(props) == {
            "id",
            "tipo",
            "nombre_tipo",
            "nota",
            "observado",
            "verificado",
            "caduca",
        }
        assert props["observado"] == "2026-11-03"
        assert "usuario-coord" not in texto
        assert "303" not in texto
        assert str(interno) not in texto
        if ruta:
            assert ruta not in texto
        assert "18:47:29" not in texto
        assert HORA not in texto
        coords = cuerpo["features"][0]["geometry"]["coordinates"]
        assert coords == [-74.068765, 4.651234]
        assert "posicion_aproximada" not in props


def test_refugio_redondeado_y_casilla(entorno):
    with _cliente(entorno) as cliente:
        csrf = _abrir(cliente)
        assert _enviar(cliente, tipo="refugio_temporal", lat="4.651234", lon="-74.068765").status_code == 201
        fila = _fila(cliente.entorno["config"], "SELECT id FROM temporales")
        rechazo = cliente.post(
            f"/coordinacion/temporales/{int(fila['id'])}/publicar",
            data={"csrf": csrf, "nota_sin_personas": "si"},
            follow_redirects=False,
        )
        assert rechazo.status_code == 400
        assert _publicar(cliente, csrf, int(fila["id"]), tipo="refugio_temporal").status_code == 303
        props = cliente.get("/temporales/sismo-prueba.geojson").json()["features"][0]
        assert props["geometry"]["coordinates"] == [-74.069, 4.651]
        assert props["properties"]["posicion_aproximada"] is True


def test_vigencia_sigue_ahi_y_cierre(entorno, monkeypatch):
    with _cliente(entorno) as cliente:
        csrf = _abrir(cliente)
        assert _enviar(cliente).status_code == 201
        fila = _fila(cliente.entorno["config"], "SELECT id FROM temporales")
        assert _publicar(cliente, csrf, int(fila["id"])).status_code == 303
        futuro = (datetime.now(timezone.utc) + timedelta(days=15)).replace(microsecond=0)
        monkeypatch.setattr(
            "receptor.temporales.ahora_utc",
            lambda: futuro.isoformat().replace("+00:00", "Z"),
        )
        cliente.app.state.cache_geojson_temporales.invalidar()
        vacio = cliente.get("/temporales/sismo-prueba.geojson").json()
        assert vacio["features"] == []
        pagina = cliente.get("/coordinacion/temporales")
        assert "vencido" in pagina.text
        sigue = cliente.post(
            f"/coordinacion/temporales/{int(fila['id'])}/verificar",
            data={"csrf": csrf},
            follow_redirects=False,
        )
        assert sigue.status_code == 303
        otra = cliente.get("/temporales/sismo-prueba.geojson").json()
        assert len(otra["features"]) == 1
        cierre = cliente.post(
            "/coordinacion/temporales/cerrar",
            data={"csrf": csrf, "clave": "sismo-prueba"},
            follow_redirects=False,
        )
        assert cierre.status_code == 303
        cerrado = cliente.get("/temporales/sismo-prueba.geojson").json()
        assert cerrado["features"] == []
        assert cerrado["cerrada"] is True
        assert _enviar(cliente).status_code == 409


def test_cierre_retencion_borra_filas(entorno):
    with _cliente(entorno) as cliente:
        csrf = _abrir(cliente)
        aceptar(cliente, token="token-coordinador")
        assert _enviar(cliente).status_code == 201
        cierre = cliente.post(
            "/coordinacion/temporales/cerrar",
            data={"csrf": csrf, "clave": "sismo-prueba"},
            follow_redirects=False,
        )
        assert cierre.status_code == 303
        conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
        vieja = (datetime.now(timezone.utc) - timedelta(days=31)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        conexion.execute("UPDATE emergencias SET cerrada_en = ?", (vieja,))
        conexion.commit()
        conexion.close()
        ejecutar(cliente.entorno["config"])
        conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
        assert conexion.execute("SELECT COUNT(*) FROM temporales").fetchone()[0] == 0
        assert conexion.execute("SELECT COUNT(*) FROM emergencias").fetchone()[0] == 0
        conexion.close()


def test_fotos_publicas(entorno, monkeypatch):
    def doble(entrada, salida):
        Path(salida).write_bytes(Path(entrada).read_bytes())
        return {"caras": 0, "placas": 0, "total": 0}

    monkeypatch.setattr("receptor.temporales.difuminar", doble)
    with _cliente(entorno) as cliente:
        csrf = _abrir(cliente)
        aceptar(cliente, token="token-coordinador")
        assert _enviar(cliente, foto=jpeg_minimo(), autoriza_guardar="true").status_code == 201
        fila = _fila(cliente.entorno["config"], "SELECT * FROM temporales")
        assert _publicar(cliente, csrf, int(fila["id"]), foto=True).status_code == 303
        geo = cliente.get("/temporales/sismo-prueba.geojson").json()
        assert "foto" not in geo["features"][0]["properties"]
        assert cliente.get(f"/temporales/sismo-prueba/fotos/{fila['id_publico']}.jpg").status_code == 404
        cierre = cliente.post(
            "/coordinacion/temporales/cerrar",
            data={"csrf": csrf, "clave": "sismo-prueba"},
            follow_redirects=False,
        )
        assert cierre.status_code == 303
    with _cliente(entorno, temporales_publicar_fotos=True) as cliente:
        csrf = _abrir(cliente, clave="sismo-fotos")
        aceptar(cliente, token="token-coordinador")
        assert _enviar(cliente, foto=jpeg_minimo(), autoriza_guardar="true").status_code == 201
        fila = _fila(cliente.entorno["config"], "SELECT * FROM temporales ORDER BY id DESC")
        pendiente = cliente.get(f"/temporales/sismo-fotos/fotos/{fila['id_publico']}.jpg")
        assert pendiente.status_code == 404
        assert _publicar(cliente, csrf, int(fila["id"]), foto=True).status_code == 303
        foto = cliente.get(f"/temporales/sismo-fotos/fotos/{fila['id_publico']}.jpg")
        assert foto.status_code == 200
        assert foto.headers["access-control-allow-origin"] == "*"
        props = cliente.get("/temporales/sismo-fotos.geojson").json()["features"][0]["properties"]
        assert "foto" in props


def test_difuminado_no_borra_archivo(entorno, monkeypatch):
    def doble(entrada, salida):
        Path(salida).write_bytes(Path(entrada).read_bytes())
        return {"caras": 0, "placas": 0, "total": 0}

    monkeypatch.setattr("receptor.temporales.difuminar", doble)
    with _cliente(entorno) as cliente:
        csrf = _abrir(cliente)
        aceptar(cliente, token="token-coordinador")
        assert _enviar(cliente, foto=jpeg_minimo(), autoriza_guardar="true").status_code == 201
        fila = _fila(cliente.entorno["config"], "SELECT * FROM temporales")
        ruta = Path(fila["foto_ruta"])
        assert ruta.is_file()
        respuesta = cliente.post(
            f"/coordinacion/temporales/{int(fila['id'])}/difuminado",
            data={"csrf": csrf, "difuminado_ok": "no"},
            follow_redirects=False,
        )
        assert respuesta.status_code == 303
        assert not ruta.exists()
        despues = _fila(cliente.entorno["config"], "SELECT foto_ruta, estado FROM temporales")
        assert despues["foto_ruta"] is None
        assert despues["estado"] == "pendiente"


def test_mis_datos_borra_temporales(entorno):
    with _cliente(entorno) as cliente:
        csrf = _abrir(cliente)
        assert _enviar(cliente).status_code == 201
        fila = _fila(cliente.entorno["config"], "SELECT id FROM temporales")
        assert _publicar(cliente, csrf, int(fila["id"])).status_code == 303
        assert cliente.get("/temporales/sismo-prueba.geojson").json()["features"]
        baja = cliente.delete("/v1/mis-datos", headers=auth("token-coordinador"))
        assert baja.status_code == 200
        assert baja.json()["temporales_borrados"] == 1
        assert cliente.get("/temporales/sismo-prueba.geojson").json()["features"] == []


def test_tope_publicos_mas_recientes(entorno):
    with _cliente(entorno, max_temporales_publicos=1) as cliente:
        csrf = _abrir(cliente)
        assert _enviar(cliente, nota="primero").status_code == 201
        assert _enviar(cliente, nota="segundo").status_code == 201
        filas = []
        conexion = sqlite3.connect(cliente.entorno["config"].ruta_sqlite)
        conexion.row_factory = sqlite3.Row
        filas = conexion.execute("SELECT id FROM temporales ORDER BY id").fetchall()
        conexion.close()
        assert _publicar(cliente, csrf, int(filas[0]["id"])).status_code == 303
        assert _publicar(cliente, csrf, int(filas[1]["id"])).status_code == 303
        features = cliente.get("/temporales/sismo-prueba.geojson").json()["features"]
        assert len(features) == 1
        assert features[0]["properties"]["nota"] == "segundo"


def test_retirado_no_sale_y_modulo_no_llama_osm_de_mas(entorno):
    with _cliente(entorno) as cliente:
        csrf = _abrir(cliente)
        antes = cliente.entorno["estado"].llamadas_identidad
        assert _enviar(cliente).status_code == 201
        fila = _fila(cliente.entorno["config"], "SELECT id FROM temporales")
        assert _publicar(cliente, csrf, int(fila["id"])).status_code == 303
        retirar = cliente.post(
            f"/coordinacion/temporales/{int(fila['id'])}/retirar",
            data={"csrf": csrf},
            follow_redirects=False,
        )
        assert retirar.status_code == 303
        assert cliente.get("/temporales/sismo-prueba.geojson").json()["features"] == []
        assert cliente.entorno["estado"].llamadas_inesperadas == []
        assert cliente.entorno["estado"].llamadas_identidad >= antes


def test_migracion_conserva_filas(entorno):
    from receptor.db import inicializar

    ruta = Path(entorno["config"].ruta_datos)
    ruta.mkdir(parents=True, exist_ok=True)
    sqlite = Path(entorno["config"].ruta_sqlite)
    conexion = sqlite3.connect(sqlite)
    conexion.execute(
        """
        CREATE TABLE aceptaciones (
            id INTEGER PRIMARY KEY,
            osm_id INTEGER NOT NULL,
            osm_usuario TEXT NOT NULL,
            fecha_utc TEXT NOT NULL,
            version_texto TEXT NOT NULL,
            version_app TEXT NOT NULL,
            revocada INTEGER NOT NULL DEFAULT 0,
            autoriza_audio INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conexion.execute(
        """
        INSERT INTO aceptaciones (osm_id, osm_usuario, fecha_utc, version_texto, version_app, revocada)
        VALUES (101, 'usuario-uno', '2026-12-01T00:00:00Z', 'privacidad-2026-12', '1.0', 0)
        """
    )
    conexion.commit()
    conexion.close()
    conexion = inicializar(entorno["config"])
    fila = conexion.execute("SELECT osm_id, osm_usuario FROM aceptaciones WHERE osm_id = 101").fetchone()
    assert fila["osm_usuario"] == "usuario-uno"
    tablas = {item[0] for item in conexion.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "emergencias" in tablas
    assert "temporales" in tablas
    assert "fotos" in tablas
    conexion.close()


def test_formulario_nuevo_y_script(entorno):
    with _cliente(entorno) as cliente:
        _abrir(cliente)
        pagina = cliente.get("/coordinacion/temporales/nuevo")
        assert pagina.status_code == 200
        assert "Usar mi ubicación" in pagina.text
        assert "/coordinacion/temporales.js" in pagina.text
        for _clave, nombre in TIPOS:
            assert nombre in pagina.text
        script = cliente.get("/coordinacion/temporales.js")
        assert script.status_code == 200
        assert "geolocation" in script.text
        assert "default-src 'self'" in pagina.headers.get("content-security-policy", "")


def test_tipos_por_defecto_y_pmu_publicado(entorno, monkeypatch, tmp_path):
    from receptor.config import TEMPORALES_TIPOS_POR_DEFECTO, cargar_config

    monkeypatch.setenv("VERSION", "0.1.0")
    monkeypatch.setenv("RUTA_DATOS", str(tmp_path / "datos-defecto"))
    monkeypatch.setenv("MODELOS_DIR", str(tmp_path / "modelos"))
    monkeypatch.setenv("USUARIOS_PERMITIDOS", "303")
    monkeypatch.delenv("TEMPORALES_TIPOS", raising=False)
    config = cargar_config()
    assert TEMPORALES_TIPOS_POR_DEFECTO == TIPOS_TEXTO
    assert config.temporales_tipos == TIPOS
    assert config.temporales_tipos_posicion_aproximada == frozenset({"refugio_temporal"})
    with _cliente(entorno) as cliente:
        csrf = _abrir(cliente, clave="sismo-pmu")
        pagina = cliente.get("/coordinacion/temporales/nuevo")
        assert pagina.status_code == 200
        for clave, nombre in TIPOS:
            assert f'value="{clave}"' in pagina.text
            assert nombre in pagina.text
        assert _enviar(cliente, tipo="pmu", nota="Puesto de mando").status_code == 201
        fila = _fila(cliente.entorno["config"], "SELECT id FROM temporales ORDER BY id DESC")
        assert _publicar(cliente, csrf, int(fila["id"]), tipo="pmu").status_code == 303
        cuerpo = cliente.get("/temporales/sismo-pmu.geojson").json()
        props = cuerpo["features"][0]["properties"]
        assert props["tipo"] == "pmu"
        assert props["nombre_tipo"] == "PMU"
        assert "posicion_aproximada" not in props
        coords = cuerpo["features"][0]["geometry"]["coordinates"]
        assert coords == [-74.068765, 4.651234]
