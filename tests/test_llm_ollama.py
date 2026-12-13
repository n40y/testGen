# ============================================================================
# tests/test_llm_ollama.py
# Backend Ollama, testé contre un faux serveur HTTP local (aucun modèle requis).
# ============================================================================

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from testgen import llm


class _Handler(BaseHTTPRequestHandler):
    reply = (200, {"message": {"content": "```python\ndef test_a(): pass\n```"},
                  "done_reason": "stop"})
    received = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).received.append((self.path, body))
        status, payload = type(self).reply
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def server(monkeypatch):
    _Handler.received = []
    httpd = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setattr(llm, "load_dotenv", lambda: None)
    for name in ("LLM_PROVIDER", "LLM_ALLOW_REMOTE", "LLM_API_KEY", "OLLAMA_NUM_CTX"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LLM_MODEL", "test-model")
    monkeypatch.setenv("OLLAMA_HOST", f"http://127.0.0.1:{httpd.server_port}")
    yield httpd
    httpd.shutdown()


def test_generate_tests_calls_local_ollama(server):
    text = llm.generate_tests("écris des tests")
    assert "def test_a" in text
    path, body = _Handler.received[0]
    assert path == "/api/chat"
    assert body["model"] == "test-model"
    assert body["stream"] is False
    assert body["options"]["temperature"] == 0.1
    assert body["options"]["num_ctx"] == 16384
    assert body["options"]["num_predict"] == 2048
    assert body["options"]["repeat_penalty"] == 1.15


def test_model_not_found_gives_pull_hint(server):
    _Handler.reply = (404, {"error": "model not found"})
    with pytest.raises(RuntimeError, match="ollama pull test-model"):
        llm.generate_tests("x")


def test_truncated_response_is_refused(server):
    _Handler.reply = (200, {"message": {"content": "def t"}, "done_reason": "length"})
    with pytest.raises(RuntimeError, match="Truncated"):
        llm.generate_tests("x")


def test_empty_response_is_refused(server):
    _Handler.reply = (200, {"message": {"content": "  "}, "done_reason": "stop"})
    with pytest.raises(RuntimeError, match="vide"):
        llm.generate_tests("x")


def test_unreachable_server_explains_how_to_start_it(monkeypatch):
    monkeypatch.setattr(llm, "load_dotenv", lambda: None)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:1")
    with pytest.raises(RuntimeError, match="ollama serve"):
        llm.generate_tests("x")


def test_remote_host_is_refused_without_explicit_opt_in(monkeypatch):
    monkeypatch.setattr(llm, "load_dotenv", lambda: None)
    monkeypatch.delenv("LLM_ALLOW_REMOTE", raising=False)
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("OLLAMA_HOST", "http://192.168.1.50:11434")
    with pytest.raises(RuntimeError, match="LLM_ALLOW_REMOTE"):
        llm._load_configuration()


def test_remote_host_allowed_with_opt_in(monkeypatch):
    monkeypatch.setattr(llm, "load_dotenv", lambda: None)
    monkeypatch.setenv("LLM_ALLOW_REMOTE", "1")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("OLLAMA_HOST", "http://192.168.1.50:11434")
    assert llm._load_configuration().host == "http://192.168.1.50:11434"


def test_lookalike_hostname_is_not_considered_local():
    assert not llm._is_local_host("http://localhost.evil.com:11434")
    assert not llm._is_local_host("http://127.0.0.1.evil.com")
    assert llm._is_local_host("http://localhost:11434")
    assert llm._is_local_host("http://[::1]:11434")


def test_anthropic_requires_a_key(monkeypatch):
    monkeypatch.setattr(llm, "load_dotenv", lambda: None)
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        llm._load_configuration()


def test_unknown_provider_is_rejected(monkeypatch):
    monkeypatch.setattr(llm, "load_dotenv", lambda: None)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_MODEL", "m")
    with pytest.raises(RuntimeError, match="inconnu"):
        llm._load_configuration()
