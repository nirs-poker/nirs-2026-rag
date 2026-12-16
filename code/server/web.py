"""Локальный HTTP-сервер чата с MySQL и общим сервисом авторизации."""

import argparse
import json
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from service import Service
from storage import Database
from urllib.parse import urlsplit
from rag import LLM, RAG
from retrieval import BM25, load_chat_corpus

CLIENT = Path(__file__).resolve().parents[1] / "client"
FRONTEND = CLIENT / "dist"
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PORT = json.loads((CLIENT.parent / "ports.json").read_text(encoding="utf-8"))["backend"]


def load_environment(path=ROOT / ".env"):
    """Читает настройки приложения, не выполняя содержимое файла как shell-код."""
    if not path.exists():
        return
    allowed = {"GROQ_API_KEY", "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL",
               "LLM_PROVIDER", "GIGACHAT_CREDENTIALS", "GIGACHAT_SCOPE", "GIGACHAT_CA_BUNDLE", "DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME", "DB_SSL_CA", "SESSION_COOKIE_SECURE", "APP_ORIGINS"}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.strip().partition("=")
        name = name.strip()
        if not separator or name not in allowed:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(name, value)


def create_server(port=DEFAULT_PORT, rag=None):
    handler = partial(ChatHandler, directory=str(FRONTEND))
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.rag = rag if rag is not None else RAG(BM25(load_chat_corpus()), LLM.from_env())
    return server


class ChatHandler(SimpleHTTPRequestHandler):
    def translate_path(self, path):
        if path.partition("?")[0] == "/":
            path = "/frontend.html"
        return super().translate_path(path)

    def do_GET(self):
        if self.path == "/api/health":
            self.json_response(200, {"status": "ok"})
        elif self.path.startswith("/api/"):
            self.api_request()
        else:
            super().do_GET()

    def json_response(self, status, body, headers=()):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def api_request(self):
        payload = None
        if self.command not in ('GET', 'HEAD'):
            if self.headers.get_content_type() != 'application/json':
                self.json_response(415, {'error': 'Ожидается JSON.'})
                return
            try:
                length = int(self.headers.get('Content-Length', 0))
                if length > 32768:
                    self.json_response(413, {'error': 'Тело запроса больше 32 КБ.'})
                    return
                if length < 1:
                    raise ValueError
                payload = json.loads(self.rfile.read(length))
            except (ValueError, UnicodeError):
                self.json_response(400, {'error': 'Некорректный JSON.'})
                return
        url = urlsplit(self.path)
        environ = {'REQUEST_METHOD': self.command, 'PATH_INFO': url.path,
                   'QUERY_STRING': url.query, 'REMOTE_ADDR': self.client_address[0]}
        for name in ('Cookie', 'Origin', 'X-CSRF-Token'):
            environ['HTTP_' + name.upper().replace('-', '_')] = self.headers.get(name, '')
        status, result, headers = Service(Database.from_env(), self.server.rag).handle(environ, payload)
        self.json_response(status, result, headers)

    do_POST = api_request
    do_PATCH = api_request
    do_DELETE = api_request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    load_environment()
    with create_server(args.port) as server:
        print(f"Покерный тренер: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
