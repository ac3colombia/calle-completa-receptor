"""Environment configuration. Real secrets stay outside the repository."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _texto(nombre: str, defecto: str = "") -> str:
    return os.environ.get(nombre, defecto).strip()


def _entero(nombre: str, defecto: int) -> int:
    bruto = _texto(nombre)
    if not bruto:
        return defecto
    return int(bruto)


def _lista_ids(nombre: str) -> frozenset[int]:
    bruto = _texto(nombre)
    if not bruto:
        return frozenset()
    ids = []
    for parte in bruto.split(","):
        parte = parte.strip()
        if parte:
            ids.append(int(parte))
    return frozenset(ids)


def _verdadero(nombre: str, defecto: bool = False) -> bool:
    bruto = _texto(nombre).lower()
    if not bruto:
        return defecto
    return bruto in {"1", "true", "verdadero", "si", "sí", "yes"}


def _lista_textos(nombre: str) -> tuple[str, ...]:
    bruto = _texto(nombre)
    if not bruto:
        return ()
    valores = []
    for parte in bruto.split(","):
        parte = parte.strip()
        if parte:
            valores.append(parte)
    return tuple(valores)


@dataclass(frozen=True)
class Config:
    version: str
    max_foto_kb: int
    max_fotos_dia: int
    max_gb: float
    usuarios_permitidos: frozenset[int]
    modo_abierto: bool
    retencion_fotos_dias: int
    limite_ip_por_minuto: int
    proxies_de_confianza: tuple[str, ...]
    osm_api_base: str
    osm_oauth_base: str
    osm_oauth_client_id: str
    osm_oauth_client_secret: str
    osm_oauth_redirect_uri: str
    coordinadores: frozenset[int]
    sesion_coord_secreto: str
    cookie_coord_segura: bool
    ruta_datos: str
    respaldo_destino: str
    respaldo_clave: str
    texto_aceptacion_version: str
    modelos_dir: str

    @property
    def ruta_sqlite(self) -> str:
        return os.path.join(self.ruta_datos, "receptor.sqlite")

    @property
    def ruta_cuarentena(self) -> str:
        return os.path.join(self.ruta_datos, "cuarentena")

    @property
    def ruta_fotos(self) -> str:
        return os.path.join(self.ruta_datos, "fotos")

    @property
    def user_agent(self) -> str:
        return f"CalleCompletaReceptor/{self.version}"


def cargar_config() -> Config:
    version = _texto("VERSION")
    if not version:
        raise RuntimeError("Falta VERSION en el entorno.")
    max_gb_bruto = _texto("MAX_GB")
    if not max_gb_bruto:
        raise RuntimeError("Falta MAX_GB en el entorno. No hay un valor por defecto.")
    max_gb = float(max_gb_bruto)
    if max_gb <= 0:
        raise RuntimeError("MAX_GB debe ser un número mayor que cero.")
    usuarios_permitidos = _lista_ids("USUARIOS_PERMITIDOS")
    modo_abierto = _verdadero("MODO_ABIERTO", False)
    if not usuarios_permitidos and not modo_abierto:
        raise RuntimeError(
            "USUARIOS_PERMITIDOS está vacía y MODO_ABIERTO no es verdadero. "
            "El servicio no arranca: una lista vacía ya no abre la API a cualquier "
            "usuario de OpenStreetMap. Indique los ids permitidos o ponga MODO_ABIERTO=true."
        )
    ruta_datos = _texto("RUTA_DATOS", "/datos")
    modelos_dir = _texto("MODELOS_DIR", "/modelos")
    return Config(
        version=version,
        max_foto_kb=_entero("MAX_FOTO_KB", 600),
        max_fotos_dia=_entero("MAX_FOTOS_DIA", 300),
        max_gb=max_gb,
        usuarios_permitidos=usuarios_permitidos,
        modo_abierto=modo_abierto,
        retencion_fotos_dias=_entero("RETENCION_FOTOS_DIAS", 365),
        limite_ip_por_minuto=_entero("LIMITE_IP_POR_MINUTO", 60),
        proxies_de_confianza=_lista_textos("PROXIES_DE_CONFIANZA"),
        osm_api_base=_texto("OSM_API_BASE", "https://api.openstreetmap.org").rstrip("/"),
        osm_oauth_base=_texto("OSM_OAUTH_BASE", "https://www.openstreetmap.org").rstrip("/"),
        osm_oauth_client_id=_texto("OSM_OAUTH_CLIENT_ID"),
        osm_oauth_client_secret=_texto("OSM_OAUTH_CLIENT_SECRET"),
        osm_oauth_redirect_uri=_texto("OSM_OAUTH_REDIRECT_URI"),
        coordinadores=_lista_ids("COORDINADORES"),
        sesion_coord_secreto=_texto("SESION_COORD_SECRETO"),
        cookie_coord_segura=_verdadero("COOKIE_COORD_SEGURA", True),
        ruta_datos=ruta_datos,
        respaldo_destino=_texto("RESPALDO_DESTINO"),
        respaldo_clave=_texto("RESPALDO_CLAVE"),
        texto_aceptacion_version=_texto("TEXTO_ACEPTACION_VERSION", "borrador-por-decidir"),
        modelos_dir=modelos_dir,
    )
