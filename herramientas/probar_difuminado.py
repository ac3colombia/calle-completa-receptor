#!/usr/bin/env python3
"""Measure how well the production blur function works on local photos.

This tool is offline. It never uploads, downloads, or calls a service.
It calls the same difuminar(ruta_entrada, ruta_salida) that the server uses.
Input photos are read only. Photo names and paths are written only inside
the output folder.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import os
import statistics
import sys
import time
from pathlib import Path

from PIL import Image, ImageOps

RAIZ = Path(__file__).resolve().parents[1]
SRC = RAIZ / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from receptor.difuminar import ErrorDifuminado, difuminar, verificar_modelos  # noqa: E402

EXTENSIONES = {".jpg", ".jpeg", ".png"}
LADO_REDUCIDO_DEFECTO = 1600
LADO_MINIATURA = 1200
VARIANTES = ("alta", "reducida")

CONDICIONES = (
    ("lejos", "lejos"),
    ("perfil", "perfil"),
    ("de_espaldas", "de espaldas"),
    ("moto", "moto"),
    ("placa_en_angulo", "placa en ángulo"),
    ("noche", "noche"),
    ("sombra_fuerte", "sombra fuerte"),
    ("lluvia", "lluvia"),
    ("contraluz", "contraluz"),
    ("sin_personas_ni_vehiculos", "sin personas ni vehículos"),
)

CAMPOS_MEDICION = (
    "archivo",
    "variante",
    "ancho",
    "alto",
    "bytes_entrada",
    "bytes_salida",
    "segundos",
    "caras",
    "placas",
    "error",
)

CAMPOS_ANOTACION = (
    "archivo",
    "caras_habia",
    "caras_legibles_alta",
    "caras_legibles_reducida",
    "placas_habia",
    "placas_legibles_alta",
    "placas_legibles_reducida",
    "zonas_difuminadas_error",
    *(clave for clave, _etiqueta in CONDICIONES),
    "nota",
    "revisada",
)

MENSAJE_MODELOS = (
    "Faltan los modelos o no coinciden con el hash fijado. "
    "Descárguelos con: python scripts/descargar_modelos.py --destino modelos\n"
    "Si están en otro directorio, asigne MODELOS_DIR a esa ruta. "
    "Esta herramienta no descarga nada."
)


class ErrorHerramienta(RuntimeError):
    """Raised when the tool must stop before processing photos."""


def _dentro_del_repositorio(ruta: Path) -> bool:
    resuelta = ruta.expanduser().resolve()
    raiz = RAIZ.resolve()
    return resuelta == raiz or raiz in resuelta.parents


def _exigir_fuera(ruta: Path, nombre: str) -> Path:
    resuelta = ruta.expanduser().resolve()
    if _dentro_del_repositorio(resuelta):
        raise ErrorHerramienta(
            f"La carpeta de {nombre} no puede estar dentro del repositorio."
        )
    return resuelta


def _clave_foto(relativo: str) -> str:
    # Stable file id so output names do not depend on nested folders.
    return hashlib.sha256(relativo.encode("utf-8")).hexdigest()[:16]


def _es_oculta(nombre: str) -> bool:
    return nombre.startswith(".")


def recorrer_fotos(entrada: Path) -> list[tuple[str, Path]]:
    """Return JPEG and PNG files, skipping hidden files and hidden folders."""
    halladas: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(entrada, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not _es_oculta(d))
        base = Path(dirpath)
        for nombre in sorted(filenames):
            if _es_oculta(nombre):
                continue
            ruta = base / nombre
            if ruta.suffix.lower() not in EXTENSIONES:
                continue
            if not ruta.is_file():
                continue
            relativo = ruta.relative_to(entrada).as_posix()
            halladas.append((relativo, ruta))
    return halladas


def _abrir_orientada(ruta: Path) -> Image.Image:
    with Image.open(ruta) as imagen:
        # Same orientation handling as difuminar._leer_bgr.
        orientada = ImageOps.exif_transpose(imagen)
        return orientada.convert("RGB")


def _redimensionar_lado(imagen: Image.Image, lado: int) -> Image.Image:
    ancho, alto = imagen.size
    mayor = max(ancho, alto)
    if mayor <= lado:
        return imagen
    escala = lado / float(mayor)
    nuevo = (max(1, int(round(ancho * escala))), max(1, int(round(alto * escala))))
    return imagen.resize(nuevo, Image.Resampling.LANCZOS)


def _guardar_jpeg(imagen: Image.Image, destino: Path, calidad: int = 90) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    imagen.save(destino, format="JPEG", quality=calidad, optimize=True)


def _miniatura(imagen: Image.Image, destino: Path) -> None:
    copia = imagen.copy()
    copia.thumbnail((LADO_MINIATURA, LADO_MINIATURA), Image.Resampling.LANCZOS)
    _guardar_jpeg(copia, destino, calidad=80)


def _cargar_licencias(ruta: Path | None) -> dict[str, dict[str, str]]:
    if ruta is None:
        return {}
    if not ruta.is_file():
        raise ErrorHerramienta("No se encontró el archivo de licencias.")
    licencias: dict[str, dict[str, str]] = {}
    with ruta.open(encoding="utf-8-sig", newline="") as fh:
        lector = csv.DictReader(fh)
        if lector.fieldnames is None:
            raise ErrorHerramienta("El CSV de licencias no tiene encabezado.")
        faltan = [c for c in ("archivo", "autor", "licencia", "enlace") if c not in lector.fieldnames]
        if faltan:
            raise ErrorHerramienta(
                "El CSV de licencias debe tener las columnas archivo, autor, licencia, enlace."
            )
        for fila in lector:
            archivo = (fila.get("archivo") or "").strip()
            if not archivo:
                continue
            licencias[archivo] = {
                "autor": (fila.get("autor") or "").strip(),
                "licencia": (fila.get("licencia") or "").strip(),
                "enlace": (fila.get("enlace") or "").strip(),
            }
            licencias[Path(archivo).name] = licencias[archivo]
    return licencias


def _licencia_de(relativo: str, licencias: dict[str, dict[str, str]]) -> dict[str, str]:
    return licencias.get(relativo) or licencias.get(Path(relativo).name) or {}


def _fila_vacia(archivo: str, variante: str, error: str) -> dict[str, str]:
    return {
        "archivo": archivo,
        "variante": variante,
        "ancho": "",
        "alto": "",
        "bytes_entrada": "",
        "bytes_salida": "",
        "segundos": "",
        "caras": "",
        "placas": "",
        "error": error,
    }


def _difuminar_variante(
    ruta_trabajo: Path,
    ruta_salida: Path,
    archivo: str,
    variante: str,
    ancho: int,
    alto: int,
) -> dict[str, str]:
    inicio = time.perf_counter()
    try:
        informe = difuminar(str(ruta_trabajo), str(ruta_salida))
        segundos = time.perf_counter() - inicio
        return {
            "archivo": archivo,
            "variante": variante,
            "ancho": str(ancho),
            "alto": str(alto),
            "bytes_entrada": str(ruta_trabajo.stat().st_size),
            "bytes_salida": str(ruta_salida.stat().st_size) if ruta_salida.is_file() else "",
            "segundos": f"{segundos:.4f}",
            "caras": str(int(informe.get("caras", 0))),
            "placas": str(int(informe.get("placas", 0))),
            "error": "",
        }
    except Exception as exc:
        segundos = time.perf_counter() - inicio
        if ruta_salida.is_file():
            try:
                ruta_salida.unlink()
            except OSError:
                pass
        fila = _fila_vacia(archivo, variante, type(exc).__name__)
        fila["ancho"] = str(ancho)
        fila["alto"] = str(alto)
        if ruta_trabajo.is_file():
            fila["bytes_entrada"] = str(ruta_trabajo.stat().st_size)
        fila["segundos"] = f"{segundos:.4f}"
        return fila


def _escribir_csv(ruta: Path, campos: tuple[str, ...] | list[str], filas: list[dict[str, str]]) -> None:
    with ruta.open("w", encoding="utf-8", newline="") as fh:
        escritor = csv.DictWriter(fh, fieldnames=list(campos), extrasaction="ignore")
        escritor.writeheader()
        for fila in filas:
            escritor.writerow({campo: fila.get(campo, "") for campo in campos})


def _texto_sin_url(valor: str) -> str:
    # The review page must stay free of remote URLs.
    bajo = valor.lower()
    if "http://" in bajo or "https://" in bajo:
        return ""
    return valor


def _html_revision(fotos: list[dict]) -> str:
    datos = json.dumps(fotos, ensure_ascii=False).replace("<", "\\u003c")
    tarjetas = []
    for foto in fotos:
        archivo = html.escape(foto["archivo"])
        clave = html.escape(foto["clave"])
        autor = html.escape(foto.get("autor") or "")
        licencia = html.escape(foto.get("licencia") or "")
        credito = ""
        if autor or licencia:
            partes = []
            if autor:
                partes.append(f"Autor: {autor}")
            if licencia:
                partes.append(f"Licencia: {licencia}")
            credito = f'<p class="credito">{" · ".join(partes)}</p>'
        error = html.escape(foto.get("error") or "")
        bloque_error = f'<p class="error">Error: {error}</p>' if error else ""
        miniaturas = foto.get("miniaturas") or {}
        grandes = foto.get("grandes") or {}

        def figura(rol: str, titulo: str) -> str:
            mini = miniaturas.get(rol)
            grande = grandes.get(rol) or mini
            if not mini:
                return (
                    f'<figure><figcaption>{html.escape(titulo)}</figcaption>'
                    f'<div class="vacia">Sin imagen</div></figure>'
                )
            return (
                f'<figure>'
                f'<figcaption>{html.escape(titulo)}</figcaption>'
                f'<button type="button" class="abrir" data-grande="{html.escape(grande)}" '
                f'data-titulo="{html.escape(titulo)} · {archivo}">'
                f'<img src="{html.escape(mini)}" alt="{html.escape(titulo)}">'
                f"</button></figure>"
            )

        tiempos = []
        for variante in VARIANTES:
            med = (foto.get("mediciones") or {}).get(variante) or {}
            if med.get("error"):
                tiempos.append(f"{variante}: error")
            elif med.get("segundos"):
                tiempos.append(
                    f"{variante}: {html.escape(str(med.get('segundos')))} s, "
                    f"caras {html.escape(str(med.get('caras', '')))}, "
                    f"placas {html.escape(str(med.get('placas', '')))}"
                )
        bloque_tiempos = (
            f'<p class="medidas">{" · ".join(tiempos)}</p>' if tiempos else ""
        )
        condiciones = "".join(
            f'<label><input type="checkbox" data-campo="{clave_c}"> {html.escape(etiqueta)}</label>'
            for clave_c, etiqueta in CONDICIONES
        )
        tarjetas.append(
            f"""
<article class="foto" data-archivo="{archivo}" data-clave="{clave}" id="foto-{clave}">
  <header>
    <h2>{archivo}</h2>
    <label class="revisada"><input type="checkbox" data-campo="revisada"> revisada</label>
  </header>
  {credito}
  {bloque_error}
  {bloque_tiempos}
  <div class="lado">
    {figura("original", "Original")}
    {figura("alta", "Difuminada alta")}
    {figura("reducida", "Difuminada reducida")}
  </div>
  <div class="campos">
    <label>Caras que había <input type="number" min="0" step="1" data-campo="caras_habia"></label>
    <label>Caras legibles tras difuminar (alta) <input type="number" min="0" step="1" data-campo="caras_legibles_alta"></label>
    <label>Caras legibles (reducida) <input type="number" min="0" step="1" data-campo="caras_legibles_reducida"></label>
    <label>Placas que había <input type="number" min="0" step="1" data-campo="placas_habia"></label>
    <label>Placas legibles (alta) <input type="number" min="0" step="1" data-campo="placas_legibles_alta"></label>
    <label>Placas legibles (reducida) <input type="number" min="0" step="1" data-campo="placas_legibles_reducida"></label>
    <label>Zonas difuminadas por error <input type="number" min="0" step="1" data-campo="zonas_difuminadas_error"></label>
  </div>
  <fieldset>
    <legend>Condiciones</legend>
    {condiciones}
  </fieldset>
  <label class="nota">Nota breve <textarea data-campo="nota" maxlength="280" rows="2"></textarea></label>
</article>
"""
        )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Revisión del difuminado</title>
<style>
body {{ font-family: sans-serif; margin: 0; background: #f4f4f4; color: #222; }}
header.barra {{ position: sticky; top: 0; background: #1f2933; color: #fff; padding: 12px 16px; z-index: 5; }}
header.barra p {{ margin: 4px 0; }}
.acciones {{ display: flex; gap: 8px; flex-wrap: wrap; margin-top: 8px; }}
.acciones button, .acciones label.boton {{ background: #fff; color: #1f2933; border: 0; padding: 8px 12px; cursor: pointer; font: inherit; font-size: 14px; display: inline-block; }}
main {{ padding: 16px; }}
.ayuda {{ background: #fff; padding: 12px 16px; margin-bottom: 16px; }}
.foto {{ background: #fff; margin: 0 0 16px; padding: 16px; scroll-margin-top: 120px; }}
.foto header {{ display: flex; justify-content: space-between; gap: 12px; align-items: center; }}
.lado {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }}
figure {{ margin: 0; }}
figcaption {{ font-size: 0.9rem; margin-bottom: 4px; }}
.abrir {{ border: 0; padding: 0; background: transparent; cursor: zoom-in; width: 100%; }}
.abrir img {{ width: 100%; height: auto; display: block; background: #ddd; }}
.vacia {{ background: #eee; min-height: 80px; display: flex; align-items: center; justify-content: center; }}
.campos {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 8px; margin-top: 12px; }}
.campos label, .nota {{ display: flex; flex-direction: column; gap: 4px; font-size: 0.9rem; }}
fieldset {{ margin: 12px 0; border: 1px solid #ccc; }}
fieldset label {{ display: inline-flex; gap: 4px; margin: 4px 8px 4px 0; }}
.credito, .medidas {{ font-size: 0.9rem; }}
.error {{ color: #9b1c1c; }}
#visor {{ display: none; position: fixed; inset: 0; background: #000; z-index: 20; }}
#visor.abierto {{ display: flex; flex-direction: column; }}
#visor .controles {{ color: #fff; padding: 8px 12px; display: flex; gap: 8px; align-items: center; }}
#lienzo {{ flex: 1; overflow: hidden; cursor: grab; }}
#lienzo img {{ transform-origin: 0 0; max-width: none; }}
@media (max-width: 800px) {{ .lado {{ grid-template-columns: 1fr; }} }}
</style>
</head>
<body>
<header class="barra">
  <strong>Revisión del difuminado</strong>
  <p id="restantes">Fotos por revisar: —</p>
  <div class="acciones">
    <button type="button" id="exportar">Exportar CSV</button>
    <label class="boton">Importar CSV <input type="file" id="importar" accept=".csv,text/csv" hidden></label>
  </div>
</header>
<main>
  <section class="ayuda">
    <p>Legible significa que una persona que conoce a alguien podría reconocer la cara, o que se pueden leer los caracteres de la placa.</p>
    <p>Las anotaciones se guardan en este navegador mientras trabaja. Use Exportar CSV para descargar anotaciones.csv e Importar CSV para continuar otro día.</p>
  </section>
  {''.join(tarjetas)}
</main>
<div id="visor" role="dialog" aria-modal="true">
  <div class="controles">
    <span id="visor-titulo"></span>
    <button type="button" id="acercar">Acercar</button>
    <button type="button" id="alejar">Alejar</button>
    <button type="button" id="cerrar">Cerrar</button>
  </div>
  <div id="lienzo"><img id="visor-img" alt=""></div>
</div>
<script>
const FOTOS = {datos};
const CLAVE_ALMACEN = "probar_difuminado_anotaciones";
const CAMPOS = {json.dumps(list(CAMPOS_ANOTACION), ensure_ascii=False)};
const CONDICIONES = {json.dumps([clave for clave, _ in CONDICIONES], ensure_ascii=False)};

function estadoVacio(archivo) {{
  const fila = {{archivo: archivo, nota: "", revisada: false}};
  CAMPOS.forEach((campo) => {{
    if (campo === "archivo" || campo === "nota" || campo === "revisada") return;
    if (CONDICIONES.indexOf(campo) >= 0) fila[campo] = false;
    else fila[campo] = "";
  }});
  return fila;
}}

function leerAlmacen() {{
  try {{
    const bruto = localStorage.getItem(CLAVE_ALMACEN);
    return bruto ? JSON.parse(bruto) : {{}};
  }} catch (err) {{
    return {{}};
  }}
}}

function guardarAlmacen(mapa) {{
  localStorage.setItem(CLAVE_ALMACEN, JSON.stringify(mapa));
}}

function tarjetaDe(archivo) {{
  return Array.from(document.querySelectorAll(".foto")).find((n) => n.dataset.archivo === archivo);
}}

function leerTarjeta(tarjeta) {{
  const fila = estadoVacio(tarjeta.dataset.archivo);
  tarjeta.querySelectorAll("[data-campo]").forEach((el) => {{
    const campo = el.dataset.campo;
    if (el.type === "checkbox") fila[campo] = el.checked;
    else fila[campo] = el.value;
  }});
  return fila;
}}

function aplicarFila(tarjeta, fila) {{
  tarjeta.querySelectorAll("[data-campo]").forEach((el) => {{
    const campo = el.dataset.campo;
    if (!(campo in fila)) return;
    if (el.type === "checkbox") {{
      const v = fila[campo];
      el.checked = v === true || v === 1 || v === "1" || v === "true" || v === "si" || v === "sí";
    }} else {{
      el.value = fila[campo] == null ? "" : String(fila[campo]);
    }}
  }});
}}

function actualizarRestantes() {{
  const total = document.querySelectorAll(".foto").length;
  const hechas = document.querySelectorAll('.foto [data-campo="revisada"]:checked').length;
  document.getElementById("restantes").textContent =
    "Fotos por revisar: " + (total - hechas) + " de " + total;
}}

function persistir() {{
  const mapa = {{}};
  document.querySelectorAll(".foto").forEach((tarjeta) => {{
    mapa[tarjeta.dataset.archivo] = leerTarjeta(tarjeta);
  }});
  guardarAlmacen(mapa);
  actualizarRestantes();
}}

function restaurar() {{
  const mapa = leerAlmacen();
  document.querySelectorAll(".foto").forEach((tarjeta) => {{
    const fila = mapa[tarjeta.dataset.archivo];
    if (fila) aplicarFila(tarjeta, fila);
  }});
  actualizarRestantes();
}}

function csvEscape(valor) {{
  const texto = valor == null ? "" : String(valor);
  if (/[",\\n]/.test(texto)) return '"' + texto.replace(/"/g, '""') + '"';
  return texto;
}}

function exportarCsv() {{
  persistir();
  const lineas = [CAMPOS.join(",")];
  document.querySelectorAll(".foto").forEach((tarjeta) => {{
    const fila = leerTarjeta(tarjeta);
    lineas.push(CAMPOS.map((campo) => {{
      let valor = fila[campo];
      if (campo === "revisada" || CONDICIONES.indexOf(campo) >= 0) valor = valor ? "1" : "0";
      return csvEscape(valor);
    }}).join(","));
  }});
  const blob = new Blob([lineas.join("\\n") + "\\n"], {{type: "text/csv;charset=utf-8"}});
  const enlace = document.createElement("a");
  enlace.href = URL.createObjectURL(blob);
  enlace.download = "anotaciones.csv";
  enlace.click();
  URL.revokeObjectURL(enlace.href);
}}

function partirCsv(texto) {{
  const filas = [];
  let actual = [];
  let campo = "";
  let enComillas = false;
  for (let i = 0; i < texto.length; i++) {{
    const c = texto[i];
    if (enComillas) {{
      if (c === '"') {{
        if (texto[i + 1] === '"') {{ campo += '"'; i++; }}
        else enComillas = false;
      }} else campo += c;
    }} else if (c === '"') enComillas = true;
    else if (c === ",") {{ actual.push(campo); campo = ""; }}
    else if (c === "\\n") {{ actual.push(campo); filas.push(actual); actual = []; campo = ""; }}
    else if (c !== "\\r") campo += c;
  }}
  if (campo.length || actual.length) {{ actual.push(campo); filas.push(actual); }}
  return filas.filter((f) => f.some((v) => v !== ""));
}}

function importarCsv(texto) {{
  const filas = partirCsv(texto);
  if (!filas.length) return;
  const encabezado = filas[0].map((v) => v.trim());
  const mapa = leerAlmacen();
  for (let i = 1; i < filas.length; i++) {{
    const fila = {{}};
    encabezado.forEach((nombre, idx) => {{ fila[nombre] = filas[i][idx] || ""; }});
    const archivo = (fila.archivo || "").trim();
    if (!archivo) continue;
    const tarjeta = tarjetaDe(archivo);
    if (!tarjeta) continue;
    aplicarFila(tarjeta, fila);
    mapa[archivo] = leerTarjeta(tarjeta);
  }}
  guardarAlmacen(mapa);
  actualizarRestantes();
}}

let escala = 1;
let origenX = 0;
let origenY = 0;
let arrastrando = false;
let ultimoX = 0;
let ultimoY = 0;

function aplicarTransform() {{
  const img = document.getElementById("visor-img");
  img.style.transform = "translate(" + origenX + "px," + origenY + "px) scale(" + escala + ")";
}}

function abrirVisor(src, titulo) {{
  const visor = document.getElementById("visor");
  const img = document.getElementById("visor-img");
  document.getElementById("visor-titulo").textContent = titulo;
  img.src = src;
  escala = 1;
  origenX = 20;
  origenY = 20;
  visor.classList.add("abierto");
  img.onload = function () {{ aplicarTransform(); }};
  aplicarTransform();
}}

function cerrarVisor() {{
  document.getElementById("visor").classList.remove("abierto");
  document.getElementById("visor-img").removeAttribute("src");
}}

document.querySelectorAll(".abrir").forEach((boton) => {{
  boton.addEventListener("click", () => abrirVisor(boton.dataset.grande, boton.dataset.titulo));
}});
document.getElementById("cerrar").addEventListener("click", cerrarVisor);
document.getElementById("acercar").addEventListener("click", () => {{ escala = Math.min(8, escala * 1.25); aplicarTransform(); }});
document.getElementById("alejar").addEventListener("click", () => {{ escala = Math.max(0.25, escala / 1.25); aplicarTransform(); }});
document.getElementById("lienzo").addEventListener("wheel", (ev) => {{
  ev.preventDefault();
  escala = ev.deltaY < 0 ? Math.min(8, escala * 1.1) : Math.max(0.25, escala / 1.1);
  aplicarTransform();
}}, {{passive: false}});
document.getElementById("lienzo").addEventListener("mousedown", (ev) => {{
  arrastrando = true; ultimoX = ev.clientX; ultimoY = ev.clientY;
}});
window.addEventListener("mouseup", () => {{ arrastrando = false; }});
window.addEventListener("mousemove", (ev) => {{
  if (!arrastrando) return;
  origenX += ev.clientX - ultimoX;
  origenY += ev.clientY - ultimoY;
  ultimoX = ev.clientX;
  ultimoY = ev.clientY;
  aplicarTransform();
}});
document.getElementById("exportar").addEventListener("click", exportarCsv);
document.getElementById("importar").addEventListener("change", (ev) => {{
  const archivo = ev.target.files && ev.target.files[0];
  if (!archivo) return;
  const lector = new FileReader();
  lector.onload = () => importarCsv(String(lector.result || ""));
  lector.readAsText(archivo);
  ev.target.value = "";
}});
document.querySelector("main").addEventListener("input", persistir);
document.querySelector("main").addEventListener("change", persistir);
restaurar();
</script>
</body>
</html>
"""


def _asegurar_modelos() -> None:
    try:
        verificar_modelos()
    except ErrorDifuminado as exc:
        raise ErrorHerramienta(MENSAJE_MODELOS) from exc
    except Exception as exc:
        raise ErrorHerramienta(MENSAJE_MODELOS) from exc


def procesar(
    entrada: Path,
    salida: Path,
    licencias: Path | None = None,
    lado_reducido: int = LADO_REDUCIDO_DEFECTO,
) -> int:
    entrada = _exigir_fuera(entrada, "entrada")
    salida = _exigir_fuera(salida, "salida")
    if not entrada.is_dir():
        raise ErrorHerramienta("La carpeta de entrada no existe.")
    if lado_reducido < 1:
        raise ErrorHerramienta("El lado reducido debe ser un entero mayor que cero.")
    if salida.exists() and not salida.is_dir():
        raise ErrorHerramienta("La ruta de salida no es una carpeta.")
    _asegurar_modelos()
    mapa_licencias = _cargar_licencias(licencias.expanduser().resolve() if licencias else None)

    salida.mkdir(parents=True, exist_ok=True)
    (salida / "alta").mkdir(exist_ok=True)
    (salida / "reducida").mkdir(exist_ok=True)
    (salida / "miniaturas").mkdir(exist_ok=True)
    trabajo = salida / ".trabajo"
    trabajo.mkdir(exist_ok=True)

    fotos = recorrer_fotos(entrada)
    mediciones: list[dict[str, str]] = []
    revision: list[dict] = []
    total = len(fotos)
    print(f"Fotos encontradas: {total}", flush=True)

    for indice, (relativo, ruta) in enumerate(fotos, start=1):
        clave = _clave_foto(relativo)
        licencia = _licencia_de(relativo, mapa_licencias)
        ficha = {
            "archivo": relativo,
            "clave": clave,
            "autor": _texto_sin_url(licencia.get("autor", "")),
            "licencia": _texto_sin_url(licencia.get("licencia", "")),
            "error": "",
            "miniaturas": {},
            "grandes": {},
            "mediciones": {},
        }
        try:
            original = _abrir_orientada(ruta)
        except Exception as exc:
            mensaje = type(exc).__name__
            ficha["error"] = mensaje
            for variante in VARIANTES:
                mediciones.append(_fila_vacia(relativo, variante, mensaje))
            revision.append(ficha)
            print(f"Progreso: {indice}/{total}", flush=True)
            continue

        mini_original = salida / "miniaturas" / f"{clave}-original.jpg"
        _miniatura(original, mini_original)
        ficha["miniaturas"]["original"] = f"miniaturas/{clave}-original.jpg"
        ficha["grandes"]["original"] = ficha["miniaturas"]["original"]

        # High variant: copy bytes so the input file is never opened for writing.
        alta_entrada = trabajo / f"{clave}-alta{ruta.suffix.lower()}"
        alta_entrada.write_bytes(ruta.read_bytes())
        reducida_img = _redimensionar_lado(original, lado_reducido)
        reducida_entrada = trabajo / f"{clave}-reducida.jpg"
        _guardar_jpeg(reducida_img, reducida_entrada)

        trabajos = {
            "alta": (alta_entrada, original.size),
            "reducida": (reducida_entrada, reducida_img.size),
        }
        errores = []
        for variante in VARIANTES:
            ruta_in, (ancho, alto) = trabajos[variante]
            ruta_out = salida / variante / f"{clave}.jpg"
            fila = _difuminar_variante(ruta_in, ruta_out, relativo, variante, ancho, alto)
            mediciones.append(fila)
            ficha["mediciones"][variante] = fila
            if fila["error"]:
                errores.append(variante)
                continue
            try:
                borrosa = _abrir_orientada(ruta_out)
                mini = salida / "miniaturas" / f"{clave}-{variante}.jpg"
                _miniatura(borrosa, mini)
                ficha["miniaturas"][variante] = f"miniaturas/{clave}-{variante}.jpg"
                ficha["grandes"][variante] = f"{variante}/{clave}.jpg"
            except Exception as exc:
                fila["error"] = type(exc).__name__
                errores.append(variante)
        if errores:
            ficha["error"] = "fallo en " + ", ".join(errores)
        for temporal in (alta_entrada, reducida_entrada):
            try:
                temporal.unlink()
            except OSError:
                pass
        revision.append(ficha)
        print(f"Progreso: {indice}/{total}", flush=True)

    try:
        trabajo.rmdir()
    except OSError:
        pass

    _escribir_csv(salida / "mediciones.csv", CAMPOS_MEDICION, mediciones)
    (salida / "revision.html").write_text(_html_revision(revision), encoding="utf-8")
    print("Listo.", flush=True)
    return 0


def _leer_csv(ruta: Path) -> list[dict[str, str]]:
    with ruta.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _verdadero(valor: str | None) -> bool:
    if valor is None:
        return False
    return str(valor).strip().lower() in {"1", "true", "verdadero", "si", "sí", "yes", "x"}


def _entero(valor: str | None) -> int:
    if valor is None:
        return 0
    texto = str(valor).strip()
    if not texto:
        return 0
    return int(float(texto.replace(",", ".")))


def _porcentaje(parte: int, total: int) -> str:
    """Format a rate without rounding a positive remainder down to zero."""
    if total <= 0:
        return "—"
    if parte <= 0:
        return "0 %"
    valor = 100.0 * parte / total
    for decimales in range(1, 8):
        redondeado = round(valor, decimales)
        if redondeado != 0:
            texto = f"{valor:.{decimales}f}".rstrip("0").rstrip(".")
            return texto.replace(".", ",") + " %"
    texto = f"{valor:.8f}".rstrip("0").rstrip(".")
    return texto.replace(".", ",") + " %"


def _numero(valor: float, decimales: int = 3) -> str:
    texto = f"{valor:.{decimales}f}".rstrip("0").rstrip(".")
    if not texto:
        texto = "0"
    return texto.replace(".", ",")


def _anotaciones_por_archivo(filas: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    mapa = {}
    for fila in filas:
        archivo = (fila.get("archivo") or "").strip()
        if archivo:
            mapa[archivo] = fila
    return mapa


def _fotos_medicion(filas: list[dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    mapa: dict[str, list[dict[str, str]]] = {}
    for fila in filas:
        archivo = (fila.get("archivo") or "").strip()
        if not archivo:
            continue
        mapa.setdefault(archivo, []).append(fila)
    return mapa


def _foto_con_error(filas: list[dict[str, str]]) -> bool:
    return any((fila.get("error") or "").strip() for fila in filas)


def _tiempos(filas: list[dict[str, str]], variante: str) -> list[float]:
    valores = []
    for fila in filas:
        if fila.get("variante") != variante:
            continue
        if (fila.get("error") or "").strip():
            continue
        texto = (fila.get("segundos") or "").strip()
        if not texto:
            continue
        valores.append(float(texto.replace(",", ".")))
    return valores


def _megapixeles(filas: list[dict[str, str]]) -> list[float]:
    vistos = set()
    valores = []
    for fila in filas:
        archivo = fila.get("archivo") or ""
        if archivo in vistos:
            continue
        if fila.get("variante") != "alta":
            continue
        if (fila.get("error") or "").strip():
            continue
        try:
            ancho = int(fila.get("ancho") or 0)
            alto = int(fila.get("alto") or 0)
        except ValueError:
            continue
        if ancho <= 0 or alto <= 0:
            continue
        vistos.add(archivo)
        valores.append((ancho * alto) / 1_000_000.0)
    return valores


def _acumular(anotaciones: list[dict[str, str]]) -> dict[str, int]:
    total = {
        "fotos": len(anotaciones),
        "caras_habia": 0,
        "caras_legibles_alta": 0,
        "caras_legibles_reducida": 0,
        "placas_habia": 0,
        "placas_legibles_alta": 0,
        "placas_legibles_reducida": 0,
        "zonas_difuminadas_error": 0,
    }
    for fila in anotaciones:
        for clave in (
            "caras_habia",
            "caras_legibles_alta",
            "caras_legibles_reducida",
            "placas_habia",
            "placas_legibles_alta",
            "placas_legibles_reducida",
            "zonas_difuminadas_error",
        ):
            total[clave] += _entero(fila.get(clave))
    return total


def _tabla_variantes(acum: dict[str, int]) -> list[dict[str, str]]:
    filas = []
    for variante in VARIANTES:
        caras_leg = acum[f"caras_legibles_{variante}"]
        placas_leg = acum[f"placas_legibles_{variante}"]
        filas.append(
            {
                "variante": variante,
                "fotos": str(acum["fotos"]),
                "caras_habia": str(acum["caras_habia"]),
                "caras_legibles": str(caras_leg),
                "porcentaje_caras": _porcentaje(caras_leg, acum["caras_habia"]),
                "placas_habia": str(acum["placas_habia"]),
                "placas_legibles": str(placas_leg),
                "porcentaje_placas": _porcentaje(placas_leg, acum["placas_habia"]),
                "zonas_difuminadas_error": str(acum["zonas_difuminadas_error"]),
            }
        )
    return filas


def resumen(salida: Path, anotaciones: Path) -> int:
    salida = _exigir_fuera(salida, "salida")
    anotaciones = anotaciones.expanduser().resolve()
    if _dentro_del_repositorio(anotaciones):
        raise ErrorHerramienta("El archivo de anotaciones no puede estar dentro del repositorio.")
    mediciones_ruta = salida / "mediciones.csv"
    if not mediciones_ruta.is_file():
        raise ErrorHerramienta("No se encontró mediciones.csv en la carpeta de salida.")
    if not anotaciones.is_file():
        raise ErrorHerramienta("No se encontró el archivo de anotaciones.")

    mediciones = _leer_csv(mediciones_ruta)
    anot_filas = _leer_csv(anotaciones)
    por_foto = _fotos_medicion(mediciones)
    por_anot = _anotaciones_por_archivo(anot_filas)

    procesadas = len(por_foto)
    con_error = sum(1 for filas in por_foto.values() if _foto_con_error(filas))
    revisadas_nombres = []
    sin_revisar = []
    for archivo in sorted(por_foto):
        fila = por_anot.get(archivo)
        if fila is not None and _verdadero(fila.get("revisada")):
            revisadas_nombres.append(archivo)
        else:
            sin_revisar.append(archivo)
    revisadas = [por_anot[nombre] | {"archivo": nombre} for nombre in revisadas_nombres]

    aviso = ""
    if sin_revisar:
        aviso = (
            f"Hay {len(sin_revisar)} foto(s) sin revisar. "
            "Las cifras de caras, placas y condiciones se calculan solo con las fotos revisadas."
        )

    acum = _acumular(revisadas)
    tabla = _tabla_variantes(acum)

    por_condicion: list[tuple[str, str, list[dict[str, str]]]] = []
    for clave, etiqueta in CONDICIONES:
        grupo = [fila for fila in revisadas if _verdadero(fila.get(clave))]
        por_condicion.append((clave, etiqueta, _tabla_variantes(_acumular(grupo))))

    tiempos = {}
    for variante in VARIANTES:
        valores = _tiempos(mediciones, variante)
        tiempos[variante] = {
            "n": len(valores),
            "mediana": statistics.median(valores) if valores else 0.0,
            "max": max(valores) if valores else 0.0,
            "total": sum(valores) if valores else 0.0,
        }
    mpx = _megapixeles(mediciones)
    promedio_mpx = (sum(mpx) / len(mpx)) if mpx else 0.0

    legibles = []
    for fila in revisadas:
        if any(
            _entero(fila.get(campo)) > 0
            for campo in (
                "caras_legibles_alta",
                "caras_legibles_reducida",
                "placas_legibles_alta",
                "placas_legibles_reducida",
            )
        ):
            legibles.append(fila["archivo"])

    lineas = ["# Resumen de la prueba de difuminado", ""]
    if aviso:
        lineas.extend([aviso, ""])
    lineas.extend(
        [
            f"- Fotos procesadas: {procesadas}",
            f"- Fotos revisadas: {len(revisadas)}",
            f"- Fotos con error: {con_error}",
            f"- Megapíxeles promedio (variante alta): {_numero(promedio_mpx, 3)}",
            "",
            "## Por variante",
            "",
            "| Variante | Fotos | Caras que había | Caras legibles | % caras | Placas que había | Placas legibles | % placas | Zonas por error |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for fila in tabla:
        lineas.append(
            "| {variante} | {fotos} | {caras_habia} | {caras_legibles} | {porcentaje_caras} | "
            "{placas_habia} | {placas_legibles} | {porcentaje_placas} | {zonas_difuminadas_error} |".format(
                **fila
            )
        )
    lineas.extend(["", "## Por condición", ""])
    for clave, etiqueta, filas_c in por_condicion:
        lineas.append(f"### {etiqueta}")
        lineas.append("")
        if filas_c[0]["fotos"] == "0":
            lineas.append("Ninguna foto revisada tiene esta condición.")
            lineas.append("")
            continue
        lineas.append(
            "| Variante | Fotos | Caras que había | Caras legibles | % caras | Placas que había | Placas legibles | % placas | Zonas por error |"
        )
        lineas.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for fila in filas_c:
            lineas.append(
                "| {variante} | {fotos} | {caras_habia} | {caras_legibles} | {porcentaje_caras} | "
                "{placas_habia} | {placas_legibles} | {porcentaje_placas} | {zonas_difuminadas_error} |".format(
                    **fila
                )
            )
        lineas.append("")
    lineas.extend(["## Tiempo por foto", ""])
    for variante in VARIANTES:
        t = tiempos[variante]
        lineas.append(
            f"- {variante}: mediana {_numero(t['mediana'], 3)} s, "
            f"máximo {_numero(t['max'], 3)} s, total {_numero(t['total'], 3)} s "
            f"({t['n']} foto(s) con tiempo)"
        )
    lineas.extend(["", "## Fotos con al menos una cara o placa legible", ""])
    if legibles:
        for nombre in legibles:
            lineas.append(f"- {nombre}")
    else:
        lineas.append("Ninguna foto revisada tiene una cara o placa legible.")
    lineas.append("")
    (salida / "resumen.md").write_text("\n".join(lineas), encoding="utf-8")

    csv_filas: list[dict[str, str]] = [
        {
            "seccion": "totales",
            "clave": "fotos_procesadas",
            "variante": "",
            "valor": str(procesadas),
        },
        {
            "seccion": "totales",
            "clave": "fotos_revisadas",
            "variante": "",
            "valor": str(len(revisadas)),
        },
        {
            "seccion": "totales",
            "clave": "fotos_con_error",
            "variante": "",
            "valor": str(con_error),
        },
        {
            "seccion": "totales",
            "clave": "fotos_sin_revisar",
            "variante": "",
            "valor": str(len(sin_revisar)),
        },
        {
            "seccion": "totales",
            "clave": "megapixeles_promedio",
            "variante": "alta",
            "valor": _numero(promedio_mpx, 3),
        },
    ]
    if aviso:
        csv_filas.insert(
            0,
            {"seccion": "aviso", "clave": "sin_revisar", "variante": "", "valor": aviso},
        )
    for fila in tabla:
        for campo, valor in fila.items():
            if campo == "variante":
                continue
            csv_filas.append(
                {
                    "seccion": "variante",
                    "clave": campo,
                    "variante": fila["variante"],
                    "valor": valor,
                }
            )
    for clave, _etiqueta, filas_c in por_condicion:
        for fila in filas_c:
            for campo, valor in fila.items():
                if campo == "variante":
                    continue
                csv_filas.append(
                    {
                        "seccion": f"condicion:{clave}",
                        "clave": campo,
                        "variante": fila["variante"],
                        "valor": valor,
                    }
                )
    for variante in VARIANTES:
        t = tiempos[variante]
        csv_filas.append(
            {"seccion": "tiempo", "clave": "mediana_s", "variante": variante, "valor": _numero(t["mediana"], 3)}
        )
        csv_filas.append(
            {"seccion": "tiempo", "clave": "max_s", "variante": variante, "valor": _numero(t["max"], 3)}
        )
        csv_filas.append(
            {"seccion": "tiempo", "clave": "total_s", "variante": variante, "valor": _numero(t["total"], 3)}
        )
    for nombre in legibles:
        csv_filas.append(
            {"seccion": "legible", "clave": "archivo", "variante": "", "valor": nombre}
        )
    _escribir_csv(salida / "resumen.csv", ("seccion", "clave", "variante", "valor"), csv_filas)
    print("Resumen escrito.", flush=True)
    return 0


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Mide el difuminado del servicio sobre fotos locales, sin red."
    )
    sub = parser.add_subparsers(dest="comando", required=True)

    p_proc = sub.add_parser("procesar", help="Difumina las fotos y arma la revisión.")
    p_proc.add_argument("--entrada", required=True)
    p_proc.add_argument("--salida", required=True)
    p_proc.add_argument("--licencias")
    p_proc.add_argument("--lado-reducido", type=int, default=LADO_REDUCIDO_DEFECTO)

    p_res = sub.add_parser("resumen", help="Cruza mediciones y anotaciones.")
    p_res.add_argument("--salida", required=True)
    p_res.add_argument("--anotaciones", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = construir_parser()
    args = parser.parse_args(argv)
    try:
        if args.comando == "procesar":
            licencias = Path(args.licencias) if args.licencias else None
            return procesar(
                Path(args.entrada),
                Path(args.salida),
                licencias=licencias,
                lado_reducido=args.lado_reducido,
            )
        if args.comando == "resumen":
            return resumen(Path(args.salida), Path(args.anotaciones))
        parser.error("Comando desconocido.")
        return 2
    except ErrorHerramienta as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
