# ============================================================================
# tests/conftest.py
# Faux serveur Ollama partagé : permet de tester le flux complet sans modèle.
# ============================================================================

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from testgen import llm


def make_handler(answer):
    """
    `answer(prompt) -> str` donne le contenu renvoyé par /api/chat.
    """
    class Handler(BaseHTTPRequestHandler):
        prompts: list[str] = []

        def _send(self, payload, status=200):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/api/tags":
                self._send({"models": [{"name": "test-model:latest"}]})
            else:
                self._send({"error": "not found"}, 404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = body["messages"][0]["content"]
            type(self).prompts.append(prompt)
            self._send({"message": {"content": answer(prompt)}, "done_reason": "stop"})

        def log_message(self, *args):
            pass

    return Handler


@pytest.fixture
def fake_ollama(monkeypatch):
    """
    Starts a fake Ollama on 127.0.0.1 and points testgen to it.
    Usage: handler = fake_ollama(lambda prompt: "```python\\n...```")
    """
    servers = []

    def start(answer):
        handler = make_handler(answer)
        httpd = HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        servers.append(httpd)
        monkeypatch.setattr(llm, "load_dotenv", lambda: None)
        for name in ("LLM_PROVIDER", "LLM_ALLOW_REMOTE", "LLM_API_KEY", "OLLAMA_NUM_CTX"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("LLM_MODEL", "test-model")
        monkeypatch.setenv("OLLAMA_HOST", f"http://127.0.0.1:{httpd.server_port}")
        return handler

    yield start
    for httpd in servers:
        httpd.shutdown()
