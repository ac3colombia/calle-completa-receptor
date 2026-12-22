"""Local fake of the OSM identity and OAuth endpoints. No live tokens."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


USUARIOS = {
    "token-secreto-ejemplo": {"id": 101, "display_name": "usuario-uno"},
    "token-usuario-dos": {"id": 202, "display_name": "usuario-dos"},
    "token-coordinador": {"id": 303, "display_name": "usuario-coord"},
    "token-no-coord": {"id": 404, "display_name": "usuario-ajeno"},
}

CODIGOS = {
    "codigo-coord": "token-coordinador",
    "codigo-ajeno": "token-no-coord",
    "codigo-usuario": "token-secreto-ejemplo",
    "codigo-usuario-dos": "token-usuario-dos",
}


CHANGESET_CALLE = {
    "id": 9001,
    "created_at": "2026-12-18T15:00:00Z",
    "closed_at": "2026-12-18T16:00:00Z",
    "open": False,
    "changes_count": 4,
    "created_count": 2,
    "modified_count": 1,
    "deleted_count": 1,
    "uid": 101,
    "user": "usuario-uno",
    "min_lat": 4.65,
    "min_lon": -74.06,
    "max_lat": 4.66,
    "max_lon": -74.05,
    "tags": {
        "created_by": "CalleCompleta 1.2",
        "hashtags": "#CalleCompleta;#AC3",
        "comment": "Andenes #CalleCompleta",
        "CalleCompleta:quest_type": "surface",
    },
}

CHANGESET_AJENO = {
    "id": 9002,
    "created_at": "2026-12-18T15:30:00Z",
    "closed_at": "2026-12-18T16:10:00Z",
    "open": False,
    "changes_count": 9,
    "created_count": 9,
    "modified_count": 0,
    "deleted_count": 0,
    "uid": 202,
    "user": "usuario-dos",
    "tags": {
        "created_by": "iD 2.0",
        "hashtags": "#survey",
        "comment": "otro editor",
    },
}

OSC_CALLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<osmChange version="0.6">
  <create>
    <node id="1" lat="4.65" lon="-74.06"/>
    <way id="2"/>
  </create>
  <modify>
    <node id="3" lat="4.651" lon="-74.061"/>
  </modify>
  <delete>
    <node id="4"/>
  </delete>
</osmChange>
"""


class EstadoFake:
    def __init__(self) -> None:
        self.llamadas_identidad = 0
        self.user_agents: list[str] = []
        self.tokens_vistos: list[str] = []
        self.changesets = [CHANGESET_CALLE, CHANGESET_AJENO]
        self.llamadas_changesets = 0
        self.llamadas_descarga_changeset = 0
        self.metodos_changeset: list[str] = []
        self.consultas_changesets: list[dict] = []
        self.fallar_changesets = False
        self.llamadas_inesperadas: list[str] = []


def iniciar_fake(estado: EstadoFake) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A003
            return

        def _leer(self) -> bytes:
            largo = int(self.headers.get("Content-Length", "0"))
            return self.rfile.read(largo) if largo else b""

        def do_GET(self) -> None:  # noqa: N802
            ruta_oauth = urlparse(self.path)
            if ruta_oauth.path == "/oauth2/authorize":
                # Local demo only. Tests never open this page.
                qs = parse_qs(ruta_oauth.query)
                redirect_uri = (qs.get("redirect_uri") or [""])[0]
                state = (qs.get("state") or [""])[0]
                if not redirect_uri or not state:
                    self.send_response(400)
                    self.end_headers()
                    return
                usuario = f"{redirect_uri}?code=codigo-usuario&state={state}"
                coord = f"{redirect_uri}?code=codigo-coord&state={state}"
                html = (
                    "<!doctype html><html lang='es'><body>"
                    "<p>API falsa de OpenStreetMap para pruebas locales.</p>"
                    f"<p><a href='{usuario}'>Entrar como mapeador</a></p>"
                    f"<p><a href='{coord}'>Entrar como coordinador</a></p>"
                    "</body></html>"
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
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
            ruta = urlparse(self.path)
            if ruta.path in {"/api/0.6/changesets", "/api/0.6/changesets.json"}:
                estado.llamadas_changesets += 1
                estado.metodos_changeset.append("GET")
                estado.user_agents.append(self.headers.get("User-Agent", ""))
                if estado.fallar_changesets:
                    self.send_response(503)
                    self.end_headers()
                    return
                qs = parse_qs(ruta.query)
                estado.consultas_changesets.append({clave: valores[0] for clave, valores in qs.items()})
                usuario = (qs.get("user") or [""])[0]
                if usuario:
                    try:
                        uid = int(usuario)
                    except ValueError:
                        self.send_response(400)
                        self.end_headers()
                        return
                    conocidos = {datos["id"] for datos in USUARIOS.values()}
                    if uid not in conocidos:
                        self.send_response(404)
                        self.end_headers()
                        return
                else:
                    uid = None
                desde = (qs.get("from") or [""])[0][:10]
                hasta = (qs.get("to") or [""])[0][:10]
                items = []
                for item in estado.changesets:
                    if uid is not None and int(item.get("uid") or 0) != uid:
                        continue
                    creado = str(item.get("created_at") or "")[:10]
                    if desde and creado and creado < desde:
                        continue
                    if hasta and creado and creado >= hasta:
                        continue
                    items.append(item)
                cuerpo = json.dumps({"version": "0.6", "changesets": items}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                self.wfile.write(cuerpo)
                return
            if ruta.path.startswith("/api/0.6/changeset/") and ruta.path.endswith("/download"):
                estado.llamadas_descarga_changeset += 1
                estado.metodos_changeset.append("GET")
                partes = ruta.path.strip("/").split("/")
                changeset_id = int(partes[3]) if len(partes) >= 5 else 0
                if changeset_id != 9001:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/xml")
                self.send_header("Content-Length", str(len(OSC_CALLE)))
                self.end_headers()
                self.wfile.write(OSC_CALLE)
                return
            if urlparse(self.path).path.startswith("/api/"):
                estado.llamadas_inesperadas.append(self.command + " " + self.path)
                self.send_response(500)
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()

        def _rechazar_escritura_osm(self) -> bool:
            ruta = urlparse(self.path).path
            if ruta.startswith("/api/0.6/changeset"):
                estado.metodos_changeset.append(self.command)
                self.send_response(405)
                self.end_headers()
                return True
            return False

        def do_PUT(self) -> None:  # noqa: N802
            if self._rechazar_escritura_osm():
                return
            self.send_response(404)
            self.end_headers()

        def do_DELETE(self) -> None:  # noqa: N802
            if self._rechazar_escritura_osm():
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            if self._rechazar_escritura_osm():
                return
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
