"""Local fake of the OSM identity and OAuth endpoints. No live tokens."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs


USUARIOS = {
    "token-secreto-ejemplo": {"id": 101, "display_name": "usuario-uno"},
    "token-usuario-dos": {"id": 202, "display_name": "usuario-dos"},
    "token-coordinador": {"id": 303, "display_name": "usuario-coord"},
    "token-no-coord": {"id": 404, "display_name": "usuario-ajeno"},
}

CODIGOS = {
    "codigo-coord": "token-coordinador",
    "codigo-ajeno": "token-no-coord",
}


class EstadoFake:
    def __init__(self) -> None:
        self.llamadas_identidad = 0
        self.user_agents: list[str] = []
        self.tokens_vistos: list[str] = []


def iniciar_fake(estado: EstadoFake) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A003
            return

        def _leer(self) -> bytes:
            largo = int(self.headers.get("Content-Length", "0"))
            return self.rfile.read(largo) if largo else b""

        def do_GET(self) -> None:  # noqa: N802
            if self.path.startswith("/api/0.6/user/details.json"):
                estado.llamadas_identidad += 1
                estado.user_agents.append(self.headers.get("User-Agent", ""))
                auth = self.headers.get("Authorization", "")
                token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
                estado.tokens_vistos.append(token)
                if token == "token-rechazado":
                    self.send_response(401)
                    self.end_headers()
                    return
                usuario = USUARIOS.get(token)
                if usuario is None:
                    self.send_response(401)
                    self.end_headers()
                    return
                cuerpo = json.dumps({"version": "0.6", "user": usuario}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                self.wfile.write(cuerpo)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            if self.path.startswith("/oauth2/token"):
                campos = parse_qs(self._leer().decode())
                codigo = (campos.get("code") or [""])[0]
                token = CODIGOS.get(codigo)
                if token is None:
                    self.send_response(401)
                    self.end_headers()
                    return
                cuerpo = json.dumps({"access_token": token, "token_type": "Bearer"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                self.wfile.write(cuerpo)
                return
            self.send_response(404)
            self.end_headers()

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    host, puerto = servidor.server_address
    return servidor, f"http://{host}:{puerto}"
