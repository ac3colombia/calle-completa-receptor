"""Environment configuration. Real secrets stay outside the repository."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

log = logging.getLogger("receptor")

# Replaced by RETENCION_MAXIMA_DIAS. Left in the environment they are ignored.
_RETENCION_ANTIGUA = ("RETENCION_FOTOS_DIAS", "RETENCION_AUDIOS_DIAS")


def _texto(nombre: str, defecto: str = "") -> str:
    return os.environ.get(nombre, defecto).strip()


def _entero(nombre: str, defecto: int) -> int:
    bruto = _texto(nombre)
    if not bruto:
        return defecto
    return int(bruto)


def _flotante(nombre: str, defecto: float) -> float:
    bruto = _texto(nombre)
    if not bruto:
        return defecto
    return float(bruto)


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


_CLAVE_TIPO = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_")
# Approved by Andrés. Keys stay lowercase and have no spaces.
TEMPORALES_TIPOS_POR_DEFECTO = (
    "escombros:Escombros,refugio_temporal:Refugio temporal,punto_acopio:Punto de acopio,"
    "pmu:PMU,punto_agua:Punto de agua,salud_temporal:Atención de salud temporal,"
    "cierre_via:Cierre de vía"
)


def parsear_tipos_temporales(bruto: str) -> tuple[tuple[str, str], ...]:
    """Parse clave:Nombre visible pairs. Keys stay lowercase and have no spaces."""
    if not bruto.strip():
        return ()
    tipos = []
    vistos = set()
    for parte in bruto.split(","):
        parte = parte.strip()
        if not parte:
            continue
        if ":" not in parte:
            raise RuntimeError(
                "TEMPORALES_TIPOS debe ser una lista de pares clave:Nombre visible."
            )
        clave, nombre = parte.split(":", 1)
        clave = clave.strip()
        nombre = nombre.strip()
        if not clave or not nombre or any(caracter not in _CLAVE_TIPO for caracter in clave):
            raise RuntimeError(
                "TEMPORALES_TIPOS: cada clave debe ir en minúsculas, sin espacios, "
                "seguida de ':' y del nombre visible."
            )
        if clave in vistos:
            raise RuntimeError("TEMPORALES_TIPOS no puede repetir una clave.")
        vistos.add(clave)
        tipos.append((clave, nombre))
    return tuple(tipos)


def validar_temporales(config: Config) -> None:
    """Refuse to start when the emergency module is on and its lists cannot work."""
    if not config.temporales_habilitado:
        return
    if not config.temporales_tipos:
        raise RuntimeError(
            "TEMPORALES_HABILITADO está activo y TEMPORALES_TIPOS está vacía. "
            "El servicio no arranca."
        )
    if config.temporales_quien_envia not in {"coordinadores", "permitidos"}:
        raise RuntimeError("TEMPORALES_QUIEN_ENVIA debe ser coordinadores o permitidos.")
    if config.temporales_quien_envia == "permitidos" and config.modo_abierto:
        raise RuntimeError(
            "TEMPORALES_QUIEN_ENVIA=permitidos no puede combinarse con MODO_ABIERTO=true. "
            "El servicio no arranca: el envío de puntos temporales no queda abierto a cualquier usuario."
        )
    claves = {clave for clave, _nombre in config.temporales_tipos}
    desconocidas = sorted(config.temporales_tipos_posicion_aproximada - claves)
    if desconocidas:
        raise RuntimeError(
            "TEMPORALES_TIPOS_POSICION_APROXIMADA incluye tipos que no están en TEMPORALES_TIPOS."
        )
    if (
        config.temporales_dias_vigencia <= 0
        or config.temporales_dias_tras_cierre <= 0
        or config.max_temporales_dia <= 0
        or config.max_temporales_publicos <= 0
    ):
        raise RuntimeError(
            "TEMPORALES_DIAS_VIGENCIA, TEMPORALES_DIAS_TRAS_CIERRE, "
            "MAX_TEMPORALES_DIA y MAX_TEMPORALES_PUBLICOS deben ser mayores que cero."
        )


def _avisar_retencion_antigua() -> None:
    presentes = [nombre for nombre in _RETENCION_ANTIGUA if _texto(nombre)]
    if presentes:
        log.warning(
            "Ignoring obsolete retention variables %s; use RETENCION_MAXIMA_DIAS",
            ",".join(presentes),
        )


@dataclass(frozen=True)
class Config:
    version: str
    max_foto_kb: int
    max_fotos_dia: int
    max_audio_kb: int
    max_audio_segundos: int
    max_audios_dia: int
    audio_modo: str
    max_traza_kb: int
    max_traza_puntos: int
    max_trazas_dia: int
    max_gb: float
    usuarios_permitidos: frozenset[int]
    modo_abierto: bool
    dias_tras_procesado: int
    retencion_maxima_dias: int
    supresion_modo: str
    dias_supresion: int
    limite_ip_por_minuto: int
    proxies_de_confianza: tuple[str, ...]
    osm_api_base: str
    osm_oauth_base: str
    osm_oauth_client_id: str
    osm_oauth_client_secret: str
    osm_oauth_redirect_uri: str
    coordinadores: frozenset[int]
    coordinacion_abierta: bool
    sesion_coord_secreto: str
    cookie_coord_segura: bool
    ruta_datos: str
    respaldo_destino: str
    respaldo_clave: str
    texto_aceptacion_version: str
    modelos_dir: str
    mapillary_usuario: str
    mapillary_token: str
    mapillary_organizacion: str
    # Defaults keep existing Config(...) constructors valid when the module stays off.
    temporales_habilitado: bool = False
    temporales_tipos: tuple[tuple[str, str], ...] = ()
    temporales_quien_envia: str = "coordinadores"
    temporales_dias_vigencia: int = 14
    temporales_dias_tras_cierre: int = 30
    temporales_tipos_posicion_aproximada: frozenset[str] = frozenset({"refugio_temporal"})
    temporales_publicar_fotos: bool = False
    max_temporales_dia: int = 200
    max_temporales_publicos: int = 2000

    @property
    def mapillary_activa(self) -> bool:
        # Upload stays off until both the account name and the token are set.
        return bool(self.mapillary_usuario and self.mapillary_token)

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
    def ruta_audios(self) -> str:
        return os.path.join(self.ruta_datos, "audios")

    @property
    def ruta_trazas(self) -> str:
        return os.path.join(self.ruta_datos, "trazas")

    @property
    def ruta_temporales(self) -> str:
        return os.path.join(self.ruta_datos, "temporales")

    def nombre_tipo_temporal(self, clave: str) -> str:
        for tipo, nombre in self.temporales_tipos:
            if tipo == clave:
                return nombre
        return clave

    @property
    def user_agent(self) -> str:
        return f"CalleCompletaReceptor/{self.version}"


def cargar_config() -> Config:
    version = _texto("VERSION")
    if not version:
        raise RuntimeError("Falta VERSION en el entorno.")
    max_gb = _flotante("MAX_GB", 20.0)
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
    audio_modo = _texto("AUDIO_MODO", "guardar") or "guardar"
    if audio_modo not in {"POR_DECIDIR", "guardar", "solo_texto"}:
        raise RuntimeError("AUDIO_MODO debe ser POR_DECIDIR, guardar o solo_texto.")
    _avisar_retencion_antigua()
    supresion_modo = _texto("SUPRESION_MODO", "inmediata") or "inmediata"
    if supresion_modo not in {"inmediata", "procesado"}:
        raise RuntimeError("SUPRESION_MODO debe ser inmediata o procesado.")
    dias_tras_procesado = _entero("DIAS_TRAS_PROCESADO", 30)
    retencion_maxima_dias = _entero("RETENCION_MAXIMA_DIAS", 180)
    dias_supresion = _entero("DIAS_SUPRESION", 30)
    if dias_tras_procesado <= 0 or retencion_maxima_dias <= 0 or dias_supresion <= 0:
        raise RuntimeError(
            "DIAS_TRAS_PROCESADO, RETENCION_MAXIMA_DIAS y DIAS_SUPRESION deben ser mayores que cero."
        )
    temporales_habilitado = _verdadero("TEMPORALES_HABILITADO", False)
    bruto_tipos = os.environ.get("TEMPORALES_TIPOS")
    if bruto_tipos is None:
        temporales_tipos = parsear_tipos_temporales(TEMPORALES_TIPOS_POR_DEFECTO)
    else:
        temporales_tipos = parsear_tipos_temporales(bruto_tipos)
    temporales_quien_envia = _texto("TEMPORALES_QUIEN_ENVIA", "coordinadores") or "coordinadores"
    aproximados = _lista_textos("TEMPORALES_TIPOS_POSICION_APROXIMADA")
    if not _texto("TEMPORALES_TIPOS_POSICION_APROXIMADA"):
        aproximados = ("refugio_temporal",)
    config = Config(
        version=version,
        max_foto_kb=_entero("MAX_FOTO_KB", 600),
        max_fotos_dia=_entero("MAX_FOTOS_DIA", 300),
        max_audio_kb=_entero("MAX_AUDIO_KB", 500),
        max_audio_segundos=_entero("MAX_AUDIO_SEGUNDOS", 60),
        max_audios_dia=_entero("MAX_AUDIOS_DIA", 1000),
        audio_modo=audio_modo,
        max_traza_kb=_entero("MAX_TRAZA_KB", 2048),
        max_traza_puntos=_entero("MAX_TRAZA_PUNTOS", 50000),
        max_trazas_dia=_entero("MAX_TRAZAS_DIA", 20),
        max_gb=max_gb,
        usuarios_permitidos=usuarios_permitidos,
        modo_abierto=modo_abierto,
        dias_tras_procesado=dias_tras_procesado,
        retencion_maxima_dias=retencion_maxima_dias,
        supresion_modo=supresion_modo,
        dias_supresion=dias_supresion,
        limite_ip_por_minuto=_entero("LIMITE_IP_POR_MINUTO", 60),
        proxies_de_confianza=_lista_textos("PROXIES_DE_CONFIANZA"),
        osm_api_base=_texto("OSM_API_BASE", "https://api.openstreetmap.org").rstrip("/"),
        osm_oauth_base=_texto("OSM_OAUTH_BASE", "https://www.openstreetmap.org").rstrip("/"),
        osm_oauth_client_id=_texto("OSM_OAUTH_CLIENT_ID"),
        osm_oauth_client_secret=_texto("OSM_OAUTH_CLIENT_SECRET"),
        osm_oauth_redirect_uri=_texto("OSM_OAUTH_REDIRECT_URI"),
        coordinadores=_lista_ids("COORDINADORES"),
        coordinacion_abierta=_verdadero("COORDINACION_ABIERTA", False),
        sesion_coord_secreto=_texto("SESION_COORD_SECRETO"),
        cookie_coord_segura=_verdadero("COOKIE_COORD_SEGURA", True),
        ruta_datos=ruta_datos,
        respaldo_destino=_texto("RESPALDO_DESTINO"),
        respaldo_clave=_texto("RESPALDO_CLAVE"),
        texto_aceptacion_version=_texto("TEXTO_ACEPTACION_VERSION", "privacidad-2026-12"),
        modelos_dir=modelos_dir,
        mapillary_usuario=_texto("MAPILLARY_USUARIO"),
        mapillary_token=_texto("MAPILLARY_TOKEN"),
        mapillary_organizacion=_texto("MAPILLARY_ORGANIZACION"),
        temporales_habilitado=temporales_habilitado,
        temporales_tipos=temporales_tipos,
        temporales_quien_envia=temporales_quien_envia,
        temporales_dias_vigencia=_entero("TEMPORALES_DIAS_VIGENCIA", 14),
        temporales_dias_tras_cierre=_entero("TEMPORALES_DIAS_TRAS_CIERRE", 30),
        temporales_tipos_posicion_aproximada=frozenset(aproximados),
        temporales_publicar_fotos=_verdadero("TEMPORALES_PUBLICAR_FOTOS", False),
        max_temporales_dia=_entero("MAX_TEMPORALES_DIA", 200),
        max_temporales_publicos=_entero("MAX_TEMPORALES_PUBLICOS", 2000),
    )
    validar_temporales(config)
    return config
