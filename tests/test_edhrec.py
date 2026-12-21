"""Card names from EDHREC matched against Arena and the collection (core/edhrec.py)."""

import json
import http.client
import threading

from cardwright import server, workspace
from cardwright.core.edhrec import NameIndex, norm


def test_norm():
    assert norm("Lim-Dûl the Necromancer") == "lim-dul the necromancer"
    assert norm("Quark’s  Bar") == "quark's bar"
    assert norm("A-Fable of the Mirror-Breaker") == norm("fable of the mirror-breaker")


def test_status(card_db):
    from cardwright.logparse import parse_files
    from conftest import SAMPLES
    owned = {"Wear // Tear": 1, "Witch Enchanter": 2}
    ix = NameIndex(card_db, owned, parse_files(SAMPLES / "Player.log").non_collectible)
    assert ix.status("Wear // Tear")["status"] == "owned"
    assert ix.status("Witch Enchanter // Witch-Blessed Meadow") == {"status": "owned", "copies": 2, "banned": False,
                                                                   "banned_commander": False}
    assert ix.status("Fable of the Mirror-Breaker")["status"] == "missing"
    assert ix.status("A-Fable of the Mirror-Breaker")["status"] == "missing"
    assert ix.status("Sol Ring")["status"] == "absent"
    assert ix.status("Mana Crypt")["status"] == "absent"  # in the database, but not collectible
    assert ix.status("Food Chain")["status"] == "missing"
    assert ix.status("No Such Card At All")["status"] == "absent"


def test_brawl_bans(card_db):
    from cardwright.logparse import parse_files
    from conftest import SAMPLES
    log = parse_files(SAMPLES / "Player.log")
    bans = log.format_bans["HistoricBrawl"]
    names = {c.name for c in card_db.by_id.values() if c.title_id in set(bans)}
    assert {"Demonic Tutor", "Nadu, Winged Wisdom", "Field of the Dead"} <= names
    cmd = {c.name for c in card_db.by_id.values() if c.title_id in set(log.format_commander_bans["HistoricBrawlRanked"])}
    assert "Yuriko, the Tiger's Shadow" in cmd
    ix = NameIndex(card_db, {"Field of the Dead": 1}, banned=names, banned_commander=cmd)
    assert ix.status("Field of the Dead") == {"status": "owned", "copies": 1, "banned": True, "banned_commander": False}
    assert ix.status("Yuriko, the Tiger's Shadow")["banned_commander"]
    assert ix.status("Demonic Tutor")["banned"] and not ix.status("Wear // Tear")["banned"]


def _post(port, body, origin=None, header=True):
    c = http.client.HTTPConnection("127.0.0.1", port)
    h = {"Content-Type": "application/json"}
    if header:
        h["X-Cardwright"] = "1"
    if origin:
        h["Origin"] = origin
    c.request("POST", "/api/cards", json.dumps(body), h)
    r = c.getresponse()
    return r.status, r.read()


def test_endpoint_origins(monkeypatch):
    monkeypatch.setattr(server, "_ws", None)
    srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        status, body = _post(port, {"names": ["Mana Crypt"]}, origin="moz-extension://abc")
        assert status == 200
        assert status == 200 and json.loads(body)["cards"]["Mana Crypt"]["status"] == "absent"
        assert _post(port, {"names": ["x"]}, origin="https://edhrec.com")[0] == 403
        assert _post(port, {"names": ["x"]}, origin="moz-extension://abc", header=False)[0] == 403
        assert _post(port, {"names": "x"})[0] == 400
        # the extension tells Cardwright from other programs on a port
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("GET", "/api/hello", headers={"Origin": "moz-extension://abc"})
        r = c.getresponse()
        assert json.loads(r.read()) == {"app": "cardwright", "home": server._home_id()}
        assert r.getheader("Access-Control-Allow-Origin") == "moz-extension://abc"
        c.request("GET", "/api/hello", headers={"Origin": "https://edhrec.com"})
        r = c.getresponse(); r.read()
        assert r.getheader("Access-Control-Allow-Origin") is None
        # the browser's preflight: allowed for an extension, refused for a web page
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("OPTIONS", "/api/cards", headers={"Origin": "moz-extension://abc",
                  "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type,x-cardwright"})
        r = c.getresponse(); r.read()
        assert r.status == 204 and r.getheader("Access-Control-Allow-Origin") == "moz-extension://abc"
        assert "X-Cardwright" in r.getheader("Access-Control-Allow-Headers")
        c.request("OPTIONS", "/api/cards", headers={"Origin": "https://edhrec.com"})
        r = c.getresponse(); r.read()
        assert r.status == 403 and r.getheader("Access-Control-Allow-Origin") is None
    finally:
        srv.shutdown()
