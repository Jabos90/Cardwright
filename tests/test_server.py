"""The local server: binds to 127.0.0.1, rejects foreign Host headers and header-less POSTs."""

import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest

from cardwright import server


@pytest.fixture(scope="module")
def port():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def req(port, method, path, host="127.0.0.1", headers=None):
    c = HTTPConnection("127.0.0.1", port, timeout=30)
    c.request(method, path, headers={"Host": host, **(headers or {})})
    r = c.getresponse()
    return r.status, r.read()


def test_page_and_state(port):
    assert req(port, "GET", "/")[0] == 200
    status, body = req(port, "GET", "/api/state")
    assert status == 200 and "sources" in json.loads(body)


def test_foreign_host_rejected(port):
    assert req(port, "GET", "/api/state", host="evil.example")[0] == 403


def test_post_needs_custom_header(port):
    assert req(port, "POST", "/api/reload")[0] == 403
    assert req(port, "POST", "/api/reload", headers={"X-Cardwright": "1"})[0] == 200


def test_every_view_answers(port):
    """Each view's API answers with filters given, as the page asks for them."""
    for path in ("/api/wishlist?formats=HistoricBrawl&precons=0",
                 "/api/boosters?formats=HistoricBrawl&mode=weighted&weights=common:1,uncommon:3&exclusive=2",
                 "/api/history", "/api/version"):
        status, body = req(port, "GET", path)
        assert status == 200, (path, body[:200])


def test_an_unexpected_error_is_answered(port, monkeypatch, capsys):
    """A bug in a view answers 500 with its message (the page shows it), not a dropped connection."""
    ws = server.workspace()
    monkeypatch.setattr(type(ws), "history", lambda self, **kw: 1 / 0)
    status, body = req(port, "GET", "/api/history")
    assert status == 500 and "ZeroDivisionError" in json.loads(body)["error"]
    status, _ = req(port, "GET", "/api/jumpin/live?since=x")  # a bad number from the page
    assert status in (409, 500)
    assert "Traceback" in "".join(capsys.readouterr())  # the log


def test_a_reload_waits_for_a_running_scan(monkeypatch):
    """A reload during a scan would read the stored scan from before it: it waits its turn."""
    import time
    order = []
    ws = server.workspace()
    monkeypatch.setattr(type(ws), "scan_now", lambda self, *a: (order.append("scan"), time.sleep(0.3), order.append("scanned"))[-1] or False)
    monkeypatch.setattr(server.Workspace, "load", classmethod(lambda cls: order.append("load") or ws))
    t = threading.Thread(target=server.scan, args=("manual",))
    t.start()
    time.sleep(0.05)
    server.reload()
    t.join()
    assert order == ["scan", "scanned", "load"]
