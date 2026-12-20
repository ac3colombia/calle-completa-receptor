"""Offline blur measurement tool: processing, review page, and summary."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import shutil
import socket
from pathlib import Path

import pytest
from PIL import Image

RAIZ = Path(__file__).resolve().parents[1]
HERRAMIENTA = RAIZ / "herramientas" / "probar_difuminado.py"
EJEMPLOS = sorted((RAIZ / "ejemplos").glob("*.jpg"))


def _cargar():
    spec = importlib.util.spec_from_file_location("probar_difuminado", HERRAMIENTA)
    modulo = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(modulo)
    return modulo


herramienta = _cargar()


def _sha256(ruta: Path) -> str:
    digest = hashlib.sha256()
    digest.update(ruta.read_bytes())
    return digest.hexdigest()


def _copiar_ejemplos(destino: Path) -> list[Path]:
    destino.mkdir(parents=True, exist_ok=True)
    copias = []
    for origen in EJEMPLOS:
        copia = destino / origen.name
        shutil.copy2(origen, copia)
        copias.append(copia)
    oculta = destino / ".oculta"
    oculta.mkdir()
    shutil.copy2(EJEMPLOS[0], oculta / "no-debe-salir.jpg")
    return copias


@pytest.fixture(scope="module")
def corrida_ejemplos(tmp_path_factory):
    base = tmp_path_factory.mktemp("difuminado")
    entrada = base / "entrada"
    salida = base / "salida"
    copias = _copiar_ejemplos(entrada)
    huellas = {ruta.name: (ruta.stat().st_size, _sha256(ruta)) for ruta in copias}
    codigo = herramienta.main(
        ["procesar", "--entrada", str(entrada), "--salida", str(salida)]
    )
    return {
        "entrada": entrada,
        "salida": salida,
        "copias": copias,
        "huellas": huellas,
        "codigo": codigo,
    }


def test_procesar_ejemplos_produce_variantes_y_revision(corrida_ejemplos):
    assert corrida_ejemplos["codigo"] == 0
    salida = corrida_ejemplos["salida"]
    fotos = [ruta.name for ruta in corrida_ejemplos["copias"]]
    assert (salida / "alta").is_dir()
    assert (salida / "reducida").is_dir()
    assert (salida / "miniaturas").is_dir()
    assert (salida / "revision.html").is_file()
    assert (salida / "mediciones.csv").is_file()

    with (salida / "mediciones.csv").open(encoding="utf-8", newline="") as fh:
        filas = list(csv.DictReader(fh))
    assert len(filas) == len(fotos) * 2
    vistos = {(fila["archivo"], fila["variante"]) for fila in filas}
    for nombre in fotos:
        assert (nombre, "alta") in vistos
        assert (nombre, "reducida") in vistos
        clave = herramienta._clave_foto(nombre)
        assert (salida / "alta" / f"{clave}.jpg").is_file()
        assert (salida / "reducida" / f"{clave}.jpg").is_file()
        assert (salida / "miniaturas" / f"{clave}-original.jpg").is_file()
        assert (salida / "miniaturas" / f"{clave}-alta.jpg").is_file()
        assert (salida / "miniaturas" / f"{clave}-reducida.jpg").is_file()
        with Image.open(salida / "miniaturas" / f"{clave}-original.jpg") as mini:
            assert max(mini.size) <= 1200

    html = (salida / "revision.html").read_text(encoding="utf-8")
    assert "Exportar CSV" in html
    assert "Importar CSV" in html
    assert "revisada" in html
    assert "no-debe-salir.jpg" not in html
    for nombre in fotos:
        assert nombre in html
    assert all(fila["archivo"] != "no-debe-salir.jpg" for fila in filas)


def test_no_toca_fotos_de_entrada(corrida_ejemplos):
    for ruta in corrida_ejemplos["copias"]:
        tamano, huella = corrida_ejemplos["huellas"][ruta.name]
        assert ruta.is_file()
        assert ruta.stat().st_size == tamano
        assert _sha256(ruta) == huella


def test_revision_html_sin_urls_remotas(corrida_ejemplos):
    html = (corrida_ejemplos["salida"] / "revision.html").read_text(encoding="utf-8")
    assert "http://" not in html
    assert "https://" not in html


def test_rechaza_entrada_o_salida_dentro_del_repositorio(tmp_path):
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    shutil.copy2(EJEMPLOS[0], fuera / "foto.jpg")
    dentro = RAIZ / "ejemplos"
    codigo_entrada = herramienta.main(
        ["procesar", "--entrada", str(dentro), "--salida", str(tmp_path / "salida-a")]
    )
    codigo_salida = herramienta.main(
        ["procesar", "--entrada", str(fuera), "--salida", str(RAIZ / "pruebas_difuminado")]
    )
    assert codigo_entrada == 2
    assert codigo_salida == 2
    assert not (RAIZ / "pruebas_difuminado").exists()


def test_foto_danada_no_detiene_y_queda_con_error(tmp_path):
    entrada = tmp_path / "entrada"
    salida = tmp_path / "salida"
    entrada.mkdir()
    shutil.copy2(EJEMPLOS[0], entrada / "buena.jpg")
    (entrada / "rota.jpg").write_bytes(b"esto no es una imagen")
    codigo = herramienta.main(
        ["procesar", "--entrada", str(entrada), "--salida", str(salida)]
    )
    assert codigo == 0
    with (salida / "mediciones.csv").open(encoding="utf-8", newline="") as fh:
        filas = list(csv.DictReader(fh))
    por_archivo = {}
    for fila in filas:
        por_archivo.setdefault(fila["archivo"], []).append(fila)
    assert "rota.jpg" in por_archivo
    assert all(fila["error"] for fila in por_archivo["rota.jpg"])
    assert any(not fila["error"] for fila in por_archivo["buena.jpg"])
    clave = herramienta._clave_foto("buena.jpg")
    assert (salida / "alta" / f"{clave}.jpg").is_file()


def test_resumen_totales_porcentajes_condiciones_y_sin_revisar(tmp_path):
    salida = tmp_path / "salida"
    salida.mkdir()
    mediciones = [
        {
            "archivo": "a.jpg",
            "variante": "alta",
            "ancho": "2000",
            "alto": "1000",
            "bytes_entrada": "10",
            "bytes_salida": "8",
            "segundos": "1.5",
            "caras": "2",
            "placas": "1",
            "error": "",
        },
        {
            "archivo": "a.jpg",
            "variante": "reducida",
            "ancho": "1600",
            "alto": "800",
            "bytes_entrada": "7",
            "bytes_salida": "6",
            "segundos": "0.5",
            "caras": "1",
            "placas": "1",
            "error": "",
        },
        {
            "archivo": "b.jpg",
            "variante": "alta",
            "ancho": "1000",
            "alto": "1000",
            "bytes_entrada": "9",
            "bytes_salida": "8",
            "segundos": "2.5",
            "caras": "0",
            "placas": "0",
            "error": "",
        },
        {
            "archivo": "b.jpg",
            "variante": "reducida",
            "ancho": "1000",
            "alto": "1000",
            "bytes_entrada": "9",
            "bytes_salida": "8",
            "segundos": "1.0",
            "caras": "0",
            "placas": "0",
            "error": "",
        },
        {
            "archivo": "c.jpg",
            "variante": "alta",
            "ancho": "800",
            "alto": "600",
            "bytes_entrada": "5",
            "bytes_salida": "",
            "segundos": "0.1",
            "caras": "",
            "placas": "",
            "error": "UnidentifiedImageError",
        },
        {
            "archivo": "c.jpg",
            "variante": "reducida",
            "ancho": "",
            "alto": "",
            "bytes_entrada": "",
            "bytes_salida": "",
            "segundos": "",
            "caras": "",
            "placas": "",
            "error": "UnidentifiedImageError",
        },
        {
            "archivo": "d.jpg",
            "variante": "alta",
            "ancho": "640",
            "alto": "480",
            "bytes_entrada": "4",
            "bytes_salida": "3",
            "segundos": "0.8",
            "caras": "1",
            "placas": "0",
            "error": "",
        },
        {
            "archivo": "d.jpg",
            "variante": "reducida",
            "ancho": "640",
            "alto": "480",
            "bytes_entrada": "4",
            "bytes_salida": "3",
            "segundos": "0.4",
            "caras": "1",
            "placas": "0",
            "error": "",
        },
    ]
    with (salida / "mediciones.csv").open("w", encoding="utf-8", newline="") as fh:
        escritor = csv.DictWriter(fh, fieldnames=list(mediciones[0].keys()))
        escritor.writeheader()
        escritor.writerows(mediciones)

    anotaciones = tmp_path / "anotaciones.csv"
    campos = [
        "archivo",
        "caras_habia",
        "caras_legibles_alta",
        "caras_legibles_reducida",
        "placas_habia",
        "placas_legibles_alta",
        "placas_legibles_reducida",
        "zonas_difuminadas_error",
        "lejos",
        "perfil",
        "de_espaldas",
        "moto",
        "placa_en_angulo",
        "noche",
        "sombra_fuerte",
        "lluvia",
        "contraluz",
        "sin_personas_ni_vehiculos",
        "nota",
        "revisada",
    ]
    filas_anot = [
        {
            "archivo": "a.jpg",
            "caras_habia": "40",
            "caras_legibles_alta": "1",
            "caras_legibles_reducida": "0",
            "placas_habia": "10",
            "placas_legibles_alta": "2",
            "placas_legibles_reducida": "1",
            "zonas_difuminadas_error": "3",
            "lejos": "1",
            "perfil": "0",
            "de_espaldas": "0",
            "moto": "0",
            "placa_en_angulo": "1",
            "noche": "0",
            "sombra_fuerte": "0",
            "lluvia": "0",
            "contraluz": "0",
            "sin_personas_ni_vehiculos": "0",
            "nota": "placa lejana",
            "revisada": "1",
        },
        {
            "archivo": "b.jpg",
            "caras_habia": "0",
            "caras_legibles_alta": "0",
            "caras_legibles_reducida": "0",
            "placas_habia": "0",
            "placas_legibles_alta": "0",
            "placas_legibles_reducida": "0",
            "zonas_difuminadas_error": "0",
            "lejos": "0",
            "perfil": "0",
            "de_espaldas": "0",
            "moto": "0",
            "placa_en_angulo": "0",
            "noche": "0",
            "sombra_fuerte": "0",
            "lluvia": "0",
            "contraluz": "0",
            "sin_personas_ni_vehiculos": "1",
            "nota": "",
            "revisada": "1",
        },
        {
            "archivo": "d.jpg",
            "caras_habia": "5",
            "caras_legibles_alta": "5",
            "caras_legibles_reducida": "5",
            "placas_habia": "0",
            "placas_legibles_alta": "0",
            "placas_legibles_reducida": "0",
            "zonas_difuminadas_error": "0",
            "lejos": "0",
            "perfil": "0",
            "de_espaldas": "0",
            "moto": "0",
            "placa_en_angulo": "0",
            "noche": "0",
            "sombra_fuerte": "0",
            "lluvia": "0",
            "contraluz": "0",
            "sin_personas_ni_vehiculos": "0",
            "nota": "",
            "revisada": "0",
        },
    ]
    with anotaciones.open("w", encoding="utf-8", newline="") as fh:
        escritor = csv.DictWriter(fh, fieldnames=campos)
        escritor.writeheader()
        escritor.writerows(filas_anot)

    codigo = herramienta.main(
        ["resumen", "--salida", str(salida), "--anotaciones", str(anotaciones)]
    )
    assert codigo == 0
    texto = (salida / "resumen.md").read_text(encoding="utf-8")
    assert "sin revisar" in texto.lower()
    assert texto.lower().index("sin revisar") < texto.lower().index("fotos procesadas")
    assert "Fotos procesadas: 4" in texto
    assert "Fotos revisadas: 2" in texto
    assert "Fotos con error: 1" in texto
    assert "2,5 %" in texto
    assert "casi 0" not in texto
    assert "### lejos" in texto
    assert "a.jpg" in texto
    with (salida / "resumen.csv").open(encoding="utf-8", newline="") as fh:
        filas = list(csv.DictReader(fh))
    valores = {(fila["seccion"], fila["clave"], fila["variante"]): fila["valor"] for fila in filas}
    assert valores[("totales", "fotos_procesadas", "")] == "4"
    assert valores[("totales", "fotos_revisadas", "")] == "2"
    assert valores[("variante", "caras_habia", "alta")] == "40"
    assert valores[("variante", "caras_legibles", "alta")] == "1"
    assert valores[("variante", "porcentaje_caras", "alta")] == "2,5 %"
    assert valores[("condicion:lejos", "caras_habia", "alta")] == "40"
    assert valores[("condicion:lejos", "porcentaje_caras", "alta")] == "2,5 %"
    assert valores[("legible", "archivo", "")] == "a.jpg"


def test_procesar_termina_con_red_bloqueada(tmp_path, monkeypatch):
    def bloqueado(*_args, **_kwargs):
        raise OSError("red bloqueada")

    monkeypatch.setattr(socket, "socket", bloqueado)
    entrada = tmp_path / "entrada"
    salida = tmp_path / "salida"
    entrada.mkdir()
    imagen = Image.new("RGB", (64, 48), (20, 40, 80))
    imagen.save(entrada / "lisa.jpg", format="JPEG", quality=85)
    codigo = herramienta.main(
        ["procesar", "--entrada", str(entrada), "--salida", str(salida)]
    )
    assert codigo == 0
    assert (salida / "mediciones.csv").is_file()
    assert (salida / "revision.html").is_file()
