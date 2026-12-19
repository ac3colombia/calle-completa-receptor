"""Defaults for environment variables that can be omitted at startup."""

from __future__ import annotations

from receptor.config import cargar_config


def _entorno_minimo(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("VERSION", "0.1.0")
    monkeypatch.setenv("RUTA_DATOS", str(tmp_path / "datos"))
    monkeypatch.setenv("MODELOS_DIR", str(tmp_path / "modelos"))
    monkeypatch.setenv("USUARIOS_PERMITIDOS", "101")
    monkeypatch.delenv("MAX_AUDIOS_DIA", raising=False)
    monkeypatch.delenv("MAX_GB", raising=False)


def test_max_audios_dia_por_defecto_es_1000(monkeypatch, tmp_path):
    _entorno_minimo(monkeypatch, tmp_path)
    config = cargar_config()
    assert config.max_audios_dia == 1000


def test_max_gb_por_defecto_es_20(monkeypatch, tmp_path):
    _entorno_minimo(monkeypatch, tmp_path)
    config = cargar_config()
    assert config.max_gb == 20.0
