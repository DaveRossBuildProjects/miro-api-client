"""Shared fixtures.

The tests never contact Miro. `miro` starts a small HTTP server on localhost and
the client talks to it over real sockets, so URL encoding, headers, JSON bodies
and error handling are exercised exactly as they would be in production.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import pytest

import miro_api


class FakeMiro:
    """Records each request and answers with queued replies, or `{}` if none are queued."""

    def __init__(self):
        self.requests = []
        self.replies = []
        self.url = None

    def reply(self, body=None, status=200, headers=None):
        self.replies.append((status, body, headers or {}))

    @property
    def last(self):
        return self.requests[-1]


def _handler_for(fake):
    class Handler(BaseHTTPRequestHandler):
        def _handle(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            url = urlsplit(self.path)
            fake.requests.append(
                SimpleNamespace(
                    method=self.command,
                    path=url.path,  # still percent-encoded, as sent
                    query=dict(parse_qsl(url.query)),
                    headers=self.headers,
                    body=json.loads(raw) if raw else None,
                )
            )
            status, body, headers = fake.replies.pop(0) if fake.replies else (200, {}, {})
            payload = b"" if body is None else (body if isinstance(body, str) else json.dumps(body)).encode()
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            if status != 204:
                self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle

        def log_message(self, *args):
            pass

    return Handler


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    """Hide the developer's real token, home folder and proxy settings from every test."""
    for name in ("MIRO_TOKEN", "MIRO_TOKEN_FILE", "MIRO_API_BASE"):
        monkeypatch.delenv(name, raising=False)
    home, cwd = tmp_path / "home", tmp_path / "cwd"
    home.mkdir()
    cwd.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.chdir(cwd)
    return SimpleNamespace(home=home, cwd=cwd)


@pytest.fixture
def miro():
    fake = FakeMiro()
    server = HTTPServer(("127.0.0.1", 0), _handler_for(fake))
    fake.url = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    yield fake
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def client(miro):
    return miro_api.MiroClient(token="test-token", base_url=miro.url)


@pytest.fixture
def sleeps(monkeypatch):
    """Replace time.sleep and collect the requested delays."""
    delays = []
    monkeypatch.setattr(miro_api.time, "sleep", delays.append)
    return delays
