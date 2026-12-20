"""Public banned-versions file matches the Calle Completa upload check."""

from __future__ import annotations

from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
RUTA = "/banned_versions.txt"
# ApplicationConstants.USER_AGENT is NAME + " " + VERSION_NAME. Current app version is 65.0.
USER_AGENT_APP = "CalleCompleta 65.0"


def _linea_bloquea(cuerpo: str, user_agent: str) -> bool:
    # Mirror VersionIsBannedChecker: split lines, then tabs; first field must equal USER_AGENT.
    for linea in cuerpo.splitlines() or [""]:
        partes = linea.split("\t")
        if partes[0] == user_agent:
            return True
    return False


def test_banned_versions_publico_vacio_sin_marca(cliente):
    respuesta = cliente.get(RUTA)
    assert respuesta.status_code == 200
    assert respuesta.headers["content-type"].startswith("text/plain")
    assert respuesta.content == b""
    assert respuesta.text == ""
    texto = respuesta.text.lower()
    for prohibido in ("ac3", "calle completa", "<html", "token", "usuario"):
        assert prohibido not in texto
    assert not _linea_bloquea(respuesta.text, USER_AGENT_APP)
    assert not _linea_bloquea(respuesta.text, "CalleCompleta 65.1")


def test_banned_versions_sin_autenticacion(cliente):
    respuesta = cliente.get(RUTA)
    assert respuesta.status_code == 200
    assert "www-authenticate" not in {clave.lower() for clave in respuesta.headers}


def test_banned_versions_documentado_en_readme():
    readme = (RAIZ / "README.md").read_text(encoding="utf-8")
    assert "GET /banned_versions.txt" in readme
    assert "CalleCompleta" in readme
    archivo = RAIZ / "src" / "receptor" / "banned_versions.txt"
    assert archivo.read_text(encoding="utf-8") == ""
