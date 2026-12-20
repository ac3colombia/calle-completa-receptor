"""Defaults for environment variables that can be omitted at startup."""

from __future__ import annotations

from receptor.config import cargar_config


def _entorno_minimo(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("VERSION", "0.1.0")
    monkeypatch.setenv("RUTA_DATOS", str(tmp_path / "datos"))
    monkeypatch.setenv("MODELOS_DIR", str(tmp_path / "modelos"))
    monkeypatch.setenv("USUARIOS_PERMITIDOS", "101")
    monkeypatch.delenv("MAX_AUDIOS_DIA", raising=False)
    monkeypatch.delenv("MAX_TRAZA_KB", raising=False)
    monkeypatch.delenv("MAX_TRAZA_PUNTOS", raising=False)
    monkeypatch.delenv("MAX_TRAZAS_DIA", raising=False)
    monkeypatch.delenv("MAX_GB", raising=False)


def test_max_audios_dia_por_defecto_es_1000(monkeypatch, tmp_path):
    _entorno_minimo(monkeypatch, tmp_path)
    config = cargar_config()
    assert config.max_audios_dia == 1000


def test_audio_modo_por_defecto_es_guardar(monkeypatch, tmp_path):
    _entorno_minimo(monkeypatch, tmp_path)
    monkeypatch.delenv("AUDIO_MODO", raising=False)
    config = cargar_config()
    assert config.audio_modo == "guardar"


def test_audio_modo_por_decidir_sigue_siendo_opcion_explicita(monkeypatch, tmp_path):
    _entorno_minimo(monkeypatch, tmp_path)
    monkeypatch.setenv("AUDIO_MODO", "POR_DECIDIR")
    config = cargar_config()
    assert config.audio_modo == "POR_DECIDIR"


def test_topes_de_traza_por_defecto(monkeypatch, tmp_path):
    _entorno_minimo(monkeypatch, tmp_path)
    config = cargar_config()
    assert config.max_traza_kb == 2048
    assert config.max_traza_puntos == 50000
    assert config.max_trazas_dia == 20


def test_max_gb_por_defecto_es_20(monkeypatch, tmp_path):
    _entorno_minimo(monkeypatch, tmp_path)
    config = cargar_config()
    assert config.max_gb == 20.0


def test_coordinacion_abierta_por_defecto_es_false(monkeypatch, tmp_path):
    _entorno_minimo(monkeypatch, tmp_path)
    monkeypatch.delenv("COORDINACION_ABIERTA", raising=False)
    config = cargar_config()
    assert config.coordinacion_abierta is False


def test_plazos_de_procesado_por_defecto(monkeypatch, tmp_path):
    _entorno_minimo(monkeypatch, tmp_path)
    monkeypatch.delenv("DIAS_TRAS_PROCESADO", raising=False)
    monkeypatch.delenv("RETENCION_MAXIMA_DIAS", raising=False)
    monkeypatch.delenv("SUPRESION_MODO", raising=False)
    monkeypatch.delenv("DIAS_SUPRESION", raising=False)
    config = cargar_config()
    assert config.dias_tras_procesado == 30
    assert config.retencion_maxima_dias == 180
    assert config.supresion_modo == "inmediata"
    assert config.dias_supresion == 30


def test_mapillary_apagada_por_defecto(monkeypatch, tmp_path):
    _entorno_minimo(monkeypatch, tmp_path)
    monkeypatch.delenv("MAPILLARY_USUARIO", raising=False)
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    config = cargar_config()
    assert config.mapillary_usuario == ""
    assert config.mapillary_token == ""
    assert config.mapillary_activa is False


def test_variables_de_retencion_antiguas_se_ignoran_con_aviso(monkeypatch, tmp_path, caplog):
    _entorno_minimo(monkeypatch, tmp_path)
    monkeypatch.setenv("RETENCION_FOTOS_DIAS", "365")
    monkeypatch.setenv("RETENCION_AUDIOS_DIAS", "90")
    monkeypatch.delenv("RETENCION_MAXIMA_DIAS", raising=False)
    caplog.set_level("WARNING")
    config = cargar_config()
    assert config.retencion_maxima_dias == 180
    assert "RETENCION_FOTOS_DIAS" in caplog.text
    assert "RETENCION_AUDIOS_DIAS" in caplog.text
