"""The Setup tab's endpoints: Arena's folder, the signed extension, Done. Uses a temporary data
folder and a made-up Arena install."""

import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest

from cardwright import paths, server, settings
from cardwright import workspace as wsmod

from test_arena import make_install


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(wsmod, "DATA", tmp_path / "data")
    monkeypatch.setattr(wsmod, "ARENA_RAW", None)
    monkeypatch.setattr(paths, "APP_DIR", tmp_path)
    monkeypatch.setattr(server, "reload", lambda: None)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], tmp_path
    srv.shutdown()


def call(port, method, path, body=None):
    c = HTTPConnection("127.0.0.1", port, timeout=30)
    c.request(method, path, body=json.dumps(body) if body is not None else None,
              headers={"X-Cardwright": "1", "Content-Type": "application/json"})
    r = c.getresponse()
    data = r.read()
    return r.status, (json.loads(data) if r.getheader("Content-Type", "").startswith("application/json") else data), r


def test_choose_arena_folder(app):
    port, tmp = app
    status, s, _ = call(port, "GET", "/api/setup")
    assert status == 200 and s["arena"]["ok"] is False and s["done"] is False and s["extension"]["xpi"] is None
    status, s, _ = call(port, "POST", "/api/setup/arena", {"folder": str(tmp)})
    assert status == 400 and "MTGA.exe" in s["error"]
    game = make_install(tmp / "Games" / "MTGA")
    status, s, _ = call(port, "POST", "/api/setup/arena", {"folder": f'"{game / "MTGA_Data"}"'})  # quotes, a subfolder
    assert status == 200 and s["arena"] == {"ok": True, "folder": str(game), "source": "chosen"}
    status, s, _ = call(port, "POST", "/api/setup/arena", {"folder": str(game / "MTGA.exe")})  # the path to MTGA.exe
    assert status == 200 and s["arena"]["folder"] == str(game)
    saved = settings.load(tmp / "data")
    assert saved["arena_folder"] == str(game) and saved["arena_source"] == "chosen"


def test_done_and_post_needs_header(app):
    port, tmp = app
    c = HTTPConnection("127.0.0.1", port, timeout=30)
    c.request("POST", "/api/setup/done")
    assert c.getresponse().status == 403
    status, s, _ = call(port, "POST", "/api/setup/done")
    assert s["done"] is True and settings.load(tmp / "data")["setup_done"] is True


def test_signed_extension_is_offered_to_firefox(app, monkeypatch):
    port, tmp = app
    (tmp / "extension").mkdir()
    (tmp / "extension" / "manifest.json").write_text('{"version": "0.2.0"}')
    monkeypatch.setattr(paths, "EXTENSION", tmp / "extension")
    assert call(port, "GET", "/api/setup")[1]["extension"]["folder_version"] == "0.2.0"
    assert call(port, "GET", "/extension/cardwright-edhrec.xpi")[0] == 404
    (tmp / "dist").mkdir()
    (tmp / "dist" / "unsigned-cardwright-edhrec-0.1.0.xpi").write_bytes(b"unsigned")
    assert call(port, "GET", "/extension/cardwright-edhrec.xpi")[0] == 404  # never the unsigned build
    (tmp / "dist" / "cardwright-edhrec-0.1.0.xpi").write_bytes(b"signed")
    status, body, r = call(port, "GET", "/extension/cardwright-edhrec.xpi")
    assert status == 200 and body == b"signed" and r.getheader("Content-Type") == "application/x-xpinstall"
    ext = call(port, "GET", "/api/setup")[1]["extension"]
    assert ext["xpi"] == "cardwright-edhrec-0.1.0.xpi" and ext["latest"] == "0.1.0"


def test_image_cache_limit(app):
    port, tmp = app
    c = call(port, "GET", "/api/setup")[1]["cache"]
    assert c == {"limit": True, "gb": 5, "used": 0}
    img = tmp / "data" / "cache" / "images"
    img.mkdir(parents=True)
    (img / "1.jpg").write_bytes(b"x" * 1000)
    status, s, _ = call(port, "POST", "/api/setup/cache", {"limit": False, "gb": 2.5})
    assert status == 200 and s["cache"] == {"limit": False, "gb": 2.5, "used": 1000}
    assert server.cache().budget is None
    call(port, "POST", "/api/setup/cache", {"limit": True, "gb": 2.5})
    assert server.cache().budget == int(2.5 * 1024**3)
    status, s, _ = call(port, "POST", "/api/setup/cache", {"limit": True, "gb": 0})
    assert status == 400 and "0.1" in s["error"]


def test_tab_icon(app):
    port, _ = app
    status, body, r = call(port, "GET", "/icon.svg")
    assert status == 200 and r.getheader("Content-Type") == "image/svg+xml" and body.startswith(b"<svg")
