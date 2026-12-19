"""Compose must publish the API only on the loopback interface."""

from __future__ import annotations

from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def test_compose_publica_solo_en_localhost():
    texto = (RAIZ / "docker-compose.yml").read_text(encoding="utf-8")
    assert "127.0.0.1:8000:8000" in texto
    # A host-wide publish such as "8000:8000" would expose the port on every interface.
    for linea in texto.splitlines():
        recorte = linea.strip().strip("-").strip().strip('"').strip("'")
        if recorte in {"8000:8000", "0.0.0.0:8000:8000"}:
            raise AssertionError("docker-compose.yml publica el puerto en todas las interfaces")
