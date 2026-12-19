"""The service must refuse to start with an empty allowlist unless open mode is on."""

from __future__ import annotations

import pytest

from receptor.config import cargar_config
from receptor.main import crear_app


def _entorno_minimo(monkeypatch, tmp_path, modo_abierto: str | None, usuarios: str) -> None:
    monkeypatch.setenv("VERSION", "0.1.0")
    monkeypatch.setenv("MAX_GB", "1")
    monkeypatch.setenv("RUTA_DATOS", str(tmp_path / "datos"))
    monkeypatch.setenv("MODELOS_DIR", str(tmp_path / "modelos"))
    monkeypatch.setenv("USUARIOS_PERMITIDOS", usuarios)
    if modo_abierto is None:
        monkeypatch.delenv("MODO_ABIERTO", raising=False)
    else:
        monkeypatch.setenv("MODO_ABIERTO", modo_abierto)


def test_lista_vacia_modo_cerrado_no_arranca(monkeypatch, tmp_path):
    _entorno_minimo(monkeypatch, tmp_path, None, "")
    with pytest.raises(RuntimeError, match="USUARIOS_PERMITIDOS"):
        cargar_config()
    _entorno_minimo(monkeypatch, tmp_path, "false", "")
    with pytest.raises(RuntimeError, match="MODO_ABIERTO"):
        config = cargar_config()
        crear_app(config)


def test_modo_abierto_lista_vacia_arranca(monkeypatch, tmp_path):
    _entorno_minimo(monkeypatch, tmp_path, "true", "")
    config = cargar_config()
    assert config.modo_abierto is True
    assert config.usuarios_permitidos == frozenset()
    app = crear_app(config)
    assert app is not None
