"""Tests for web/app.py with the agent faked out (no network, no key needed beyond a dummy)."""

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from reviewer.agent import Run  # noqa: E402
from reviewer.schemas import FunctionReport, Vulnerability  # noqa: E402
from web import app as web  # noqa: E402

SRC = b'import os\n\ndef ping(h):\n    os.system("ping " + h)\n\ndef ok():\n    return 1\n'


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy")

    def fake(root, fn, **kw):
        vulns = [Vulnerability("command_injection", [4])] if fn.name == "ping" else []
        return Run(FunctionReport(fn.file, fn.name, vulns), 1, 0)
    monkeypatch.setattr(web, "review_function", fake)
    return TestClient(web.app)


def test_index_page(client):
    assert "Find vulnerabilities" in client.get("/").text


def test_review_lists_vulnerabilities_with_code(client):
    body = client.post("/api/review", files={"file": ("a.py", SRC)}).json()
    assert body["total"] == 1
    ping = next(f for f in body["functions"] if f["function"] == "ping")
    assert ping["vulnerabilities"][0]["lines"] == [{"line": 4, "code": '    os.system("ping " + h)'}]


@pytest.mark.parametrize("name,data,status", [
    ("a.txt", SRC, 400), ("a.py", b"def (:", 400), ("a.py", b"x" * 200_001, 413)])
def test_bad_uploads_are_rejected(client, name, data, status):
    assert client.post("/api/review", files={"file": (name, data)}).status_code == status


def test_missing_key_is_503(client, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    assert client.post("/api/review", files={"file": ("a.py", SRC)}).status_code == 503
