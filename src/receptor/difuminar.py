"""Face and plate blur. CPU inference with ONNX Runtime.

Interface: difuminar(ruta_entrada, ruta_salida) -> informe
"""

from __future__ import annotations

import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps

RAIZ = Path(__file__).resolve().parents[2]
MANIFIESTO = RAIZ / "modelos" / "manifiesto.json"

CARA_ARCHIVO = "face_detection_yunet_2023mar.onnx"
PLACA_ARCHIVO = "license_plate_detector_small_int8.onnx"
ENTRADA = 640
UMBRAL_CARA = 0.55
UMBRAL_PLACA = 0.35
MARGEN = 0.18


class ErrorDifuminado(RuntimeError):
    """Raised when detection or writing the blurred image fails."""


def _sha256(ruta: Path) -> str:
    digest = hashlib.sha256()
    with ruta.open("rb") as fh:
        for bloque in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(bloque)
    return digest.hexdigest()


def _directorio_modelos() -> Path:
    return Path(os.environ.get("MODELOS_DIR", str(RAIZ / "modelos")))


def verificar_modelos(directorio: Path | None = None) -> None:
    directorio = directorio or _directorio_modelos()
    manifiesto = json.loads(MANIFIESTO.read_text(encoding="utf-8"))
    for modelo in manifiesto["modelos"]:
        ruta = directorio / modelo["archivo"]
        if not ruta.is_file():
            raise ErrorDifuminado(f"Falta el modelo {modelo['archivo']}.")
        if ruta.stat().st_size != modelo["bytes"] or _sha256(ruta) != modelo["sha256"]:
            raise ErrorDifuminado(f"El modelo {modelo['archivo']} no coincide con el hash fijado.")


@lru_cache(maxsize=1)
def _sesiones() -> tuple[ort.InferenceSession, ort.InferenceSession]:
    verificar_modelos()
    directorio = _directorio_modelos()
    opciones = ort.SessionOptions()
    opciones.intra_op_num_threads = 1
    cara = ort.InferenceSession(
        str(directorio / CARA_ARCHIVO),
        sess_options=opciones,
        providers=["CPUExecutionProvider"],
    )
    placa = ort.InferenceSession(
        str(directorio / PLACA_ARCHIVO),
        sess_options=opciones,
        providers=["CPUExecutionProvider"],
    )
    return cara, placa


def _nms(cajas: list[list[float]], puntajes: list[float], umbral: float) -> list[int]:
    if not cajas:
        return []
    boxes = np.asarray(cajas, dtype=np.float32)
    scores = np.asarray(puntajes, dtype=np.float32)
    x1, y1, x2, y2 = boxes.T
    areas = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    orden = scores.argsort()[::-1]
    conservar: list[int] = []
    while orden.size:
        i = int(orden[0])
        conservar.append(i)
        xx1 = np.maximum(x1[i], x1[orden[1:]])
        yy1 = np.maximum(y1[i], y1[orden[1:]])
        xx2 = np.minimum(x2[i], x2[orden[1:]])
        yy2 = np.minimum(y2[i], y2[orden[1:]])
        inter = np.maximum(0, xx2 - xx1) * np.maximum(0, yy2 - yy1)
        iou = inter / (areas[i] + areas[orden[1:]] - inter + 1e-6)
        orden = orden[1:][iou <= umbral]
    return conservar


def _fusionar(detecciones: list[tuple[list[float], float]], umbral: float) -> list[list[float]]:
    if not detecciones:
        return []
    cajas = [d[0] for d in detecciones]
    puntajes = [d[1] for d in detecciones]
    return [cajas[i] for i in _nms(cajas, puntajes, umbral)]


def _leer_bgr(ruta: str) -> np.ndarray:
    with Image.open(ruta) as imagen:
        imagen = ImageOps.exif_transpose(imagen)
        rgb = imagen.convert("RGB")
        arr = np.asarray(rgb)
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def _detectar_caras(sesion: ort.InferenceSession, bgr: np.ndarray) -> list[tuple[list[float], float]]:
    alto, ancho = bgr.shape[:2]
    # Stretch to the fixed YuNet input so large faces shrink into the trained range.
    reducido = cv2.resize(bgr, (ENTRADA, ENTRADA), interpolation=cv2.INTER_LINEAR)
    blob = reducido.astype(np.float32).transpose(2, 0, 1)[None, ...]
    salidas = sesion.run(None, {"input": blob})
    nombres = [salida.name for salida in sesion.get_outputs()]
    mapa = dict(zip(nombres, salidas))
    halladas: list[tuple[list[float], float]] = []
    for stride in (8, 16, 32):
        cls = mapa[f"cls_{stride}"][0, :, 0]
        obj = mapa[f"obj_{stride}"][0, :, 0]
        bbox = mapa[f"bbox_{stride}"][0]
        cols = ENTRADA // stride
        filas = ENTRADA // stride
        for idx in range(filas * cols):
            fila, col = divmod(idx, cols)
            cls_score = min(max(float(cls[idx]), 0.0), 1.0)
            obj_score = min(max(float(obj[idx]), 0.0), 1.0)
            puntaje = (cls_score * obj_score) ** 0.5
            if puntaje < UMBRAL_CARA:
                continue
            cx = (col + float(bbox[idx, 0])) * stride
            cy = (fila + float(bbox[idx, 1])) * stride
            bw = float(np.exp(bbox[idx, 2])) * stride
            bh = float(np.exp(bbox[idx, 3])) * stride
            x1 = (cx - bw / 2.0) * ancho / ENTRADA
            y1 = (cy - bh / 2.0) * alto / ENTRADA
            x2 = (cx + bw / 2.0) * ancho / ENTRADA
            y2 = (cy + bh / 2.0) * alto / ENTRADA
            halladas.append(([x1, y1, x2, y2], puntaje))
    return halladas


def _detectar_placas(sesion: ort.InferenceSession, bgr: np.ndarray) -> list[tuple[list[float], float]]:
    alto, ancho = bgr.shape[:2]
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    reducido = cv2.resize(rgb, (ENTRADA, ENTRADA), interpolation=cv2.INTER_LINEAR)
    tensor = (reducido.astype(np.float32) / 255.0).transpose(2, 0, 1)[None, ...]
    puntajes, cajas = sesion.run(None, {"pixel_values": tensor})
    halladas: list[tuple[list[float], float]] = []
    for i in range(puntajes.shape[1]):
        puntaje = float(puntajes[0, i, 0])
        if puntaje < UMBRAL_PLACA:
            continue
        cx, cy, bw, bh = (float(v) for v in cajas[0, i])
        halladas.append(
            (
                [
                    (cx - bw / 2.0) * ancho,
                    (cy - bh / 2.0) * alto,
                    (cx + bw / 2.0) * ancho,
                    (cy + bh / 2.0) * alto,
                ],
                puntaje,
            )
        )
    return halladas


def _mosaicos(bgr: np.ndarray, lado: int = 640, solape: float = 0.30) -> list[tuple[int, int, np.ndarray]]:
    alto, ancho = bgr.shape[:2]
    if max(alto, ancho) <= lado:
        return []
    paso = max(1, int(lado * (1.0 - solape)))
    ys = list(range(0, max(1, alto - lado + 1), paso))
    xs = list(range(0, max(1, ancho - lado + 1), paso))
    if ys[-1] != max(0, alto - lado):
        ys.append(max(0, alto - lado))
    if xs[-1] != max(0, ancho - lado):
        xs.append(max(0, ancho - lado))
    salida = []
    for y in ys:
        for x in xs:
            salida.append((x, y, bgr[y : min(alto, y + lado), x : min(ancho, x + lado)]))
    return salida


def _expandir(caja: list[float], ancho: int, alto: int) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = caja
    bw = max(1.0, x2 - x1)
    bh = max(1.0, y2 - y1)
    x1 -= bw * MARGEN
    y1 -= bh * MARGEN
    x2 += bw * MARGEN
    y2 += bh * MARGEN
    return (
        max(0, int(x1)),
        max(0, int(y1)),
        min(ancho, int(np.ceil(x2))),
        min(alto, int(np.ceil(y2))),
    )


def _borrar_region(bgr: np.ndarray, caja: list[float]) -> None:
    alto, ancho = bgr.shape[:2]
    x1, y1, x2, y2 = _expandir(caja, ancho, alto)
    if x2 <= x1 or y2 <= y1:
        return
    region = bgr[y1:y2, x1:x2]
    lado = max(region.shape[0], region.shape[1])
    kernel = max(15, (lado // 2) | 1)
    bgr[y1:y2, x1:x2] = cv2.GaussianBlur(region, (kernel, kernel), 0)


def difuminar(ruta_entrada: str, ruta_salida: str) -> dict:
    """Blur detected faces and plates. Returns counts of blurred regions."""
    try:
        cara_ses, placa_ses = _sesiones()
        bgr = _leer_bgr(ruta_entrada)
    except ErrorDifuminado:
        raise
    except Exception as exc:
        raise ErrorDifuminado("No se pudo leer la imagen para difuminar.") from exc

    caras_det = _detectar_caras(cara_ses, bgr)
    placas_det = _detectar_placas(placa_ses, bgr)
    for x0, y0, recorte in _mosaicos(bgr):
        for caja, puntaje in _detectar_caras(cara_ses, recorte):
            caras_det.append(([caja[0] + x0, caja[1] + y0, caja[2] + x0, caja[3] + y0], puntaje))
        for caja, puntaje in _detectar_placas(placa_ses, recorte):
            placas_det.append(([caja[0] + x0, caja[1] + y0, caja[2] + x0, caja[3] + y0], puntaje))

    caras = _fusionar(caras_det, 0.3)
    placas = _fusionar(placas_det, 0.4)
    for caja in caras:
        _borrar_region(bgr, caja)
    for caja in placas:
        _borrar_region(bgr, caja)

    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    try:
        Image.fromarray(rgb).save(ruta_salida, format="JPEG", quality=85, optimize=True)
    except Exception as exc:
        raise ErrorDifuminado("No se pudo guardar la imagen difuminada.") from exc

    informe = {"caras": len(caras), "placas": len(placas), "total": len(caras) + len(placas)}
    return informe
