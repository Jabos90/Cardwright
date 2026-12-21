"""The card image cache and the set icons, with Scryfall faked (no network)."""

import json
import os

import pytest

from cardwright import images
from cardwright.images import Cache, ImageError


def fill(root, name, size, age):
    p = root / "images" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * size)
    os.utime(p, (age, age))


def test_limit_removes_least_recently_used(tmp_path):
    c = Cache(tmp_path / "cache", tmp_path / "symbols", budget=250)
    for i, age in enumerate((1000, 3000, 2000)):
        fill(c.root, f"{i}.jpg", 100, age)
    c._evict()
    assert sorted(f.name for f in (c.root / "images").iterdir()) == ["1.jpg", "2.jpg"]
    assert c.size() == 200


def test_no_limit_keeps_everything(tmp_path):
    c = Cache(tmp_path / "cache", tmp_path / "symbols", budget=None)
    for i in range(3):
        fill(c.root, f"{i}.jpg", 100, 1000 + i)
    c._evict()
    assert c.size() == 300


@pytest.fixture
def scryfall(monkeypatch):
    calls = []
    sets = {"dom": "https://svgs.scryfall.io/sets/dom.svg", "blb": "https://svgs.scryfall.io/sets/blb.svg"}

    def get(url):
        calls.append(url)
        code = url.rsplit("/", 1)[1]
        if url.endswith("/sets"):
            return json.dumps({"data": [{"code": "dom", "arena_code": "dar"}, {"code": "blb", "arena_code": "blb"}]}).encode()
        if url.startswith(images.API + "/sets/") and code in sets:
            return json.dumps({"icon_svg_uri": sets[code]}).encode()
        if url.startswith("https://svgs.scryfall.io/"):
            return f"<svg>{code}</svg>".encode()
        raise ImageError("404")

    monkeypatch.setattr(images, "_get", get)
    monkeypatch.setattr(images, "_missing", set())
    return calls


def test_set_icons_are_kept_apart_from_the_cache_and_never_trimmed(tmp_path, scryfall):
    c = Cache(tmp_path / "cache", tmp_path / "symbols", budget=1)
    assert c.set_icon("BLB") == b"<svg>blb.svg</svg>"
    assert (tmp_path / "symbols" / "sets" / "blb.svg").exists()
    fill(c.root, "big.jpg", 100, 1000)
    c._evict()
    assert (tmp_path / "symbols" / "sets" / "blb.svg").exists() and c.size() == 0
    n = len(scryfall)
    c.set_icon("blb")
    assert len(scryfall) == n  # from disk


def test_old_cached_icons_move_to_the_symbols_folder(tmp_path, scryfall):
    c = Cache(tmp_path / "cache", tmp_path / "symbols")
    (c.root / "sets").mkdir(parents=True)
    (c.root / "sets" / "eoe.svg").write_bytes(b"<svg>old</svg>")
    assert c.set_icon("eoe") == b"<svg>old</svg>" and not scryfall
    assert not (c.root / "sets" / "eoe.svg").exists()


def test_arena_codes_are_looked_up(tmp_path, scryfall):
    c = Cache(tmp_path / "cache", tmp_path / "symbols")
    assert c.set_icon("DAR") == b"<svg>dom.svg</svg>"


def test_unknown_set_is_asked_for_once(tmp_path, scryfall):
    c = Cache(tmp_path / "cache", tmp_path / "symbols")
    for _ in range(2):
        with pytest.raises(ImageError):
            c.set_icon("zzz")
    assert sum(u.endswith("/sets/zzz") for u in scryfall) == 1


def test_new_files_keep_the_limit_without_a_walk_each_time(tmp_path, monkeypatch):
    """The size is counted once, then kept up as files are added: over the budget, the oldest go."""
    c = Cache(tmp_path / "cache", tmp_path / "symbols", budget=250)
    fill(c.root, "old.jpg", 100, 1000)
    c._evict()  # the first count
    walks = []
    real = type(c.root).rglob
    monkeypatch.setattr(type(c.root), "rglob", lambda self, pat: walks.append(1) or real(self, pat))
    c._keep(c._file("images", "a", "jpg"), b"x" * 100)  # 200: within the budget, no walk
    assert walks == []
    c._keep(c._file("images", "b", "jpg"), b"x" * 100)  # 300: over, the oldest goes
    assert len(walks) == 1 and not (c.root / "images" / "old.jpg").exists()
    assert not list(c.root.rglob("*.tmp"))


def test_a_damaged_cache_file_is_fetched_again(tmp_path, monkeypatch):
    c = Cache(tmp_path / "cache", tmp_path / "symbols", budget=None)
    c._file("cards", "5", "json").write_text('{"name": "Hal', encoding="utf-8")  # cut short
    monkeypatch.setattr(images, "_get", lambda url: json.dumps({"name": "Shock", "set": "m19",
                        "image_uris": {"normal": "https://cards.scryfall.io/x.jpg"}}).encode())
    assert c.card(5, "Shock")["name"] == "Shock"


def test_an_unreadable_answer_is_an_image_error(tmp_path, monkeypatch):
    c = Cache(tmp_path / "cache", tmp_path / "symbols", budget=None)
    monkeypatch.setattr(images, "_get", lambda url: b"<html>busy</html>")
    with pytest.raises(ImageError):
        c.card(6, "Shock")


def test_a_host_that_failed_answers_at_once(monkeypatch):
    """A connection cut by Scryfall: the reason in a few words, and the next request for 30 s gets
    the same answer without another wait."""
    import ssl
    import urllib.error
    calls = []

    def cut(req, timeout):
        calls.append(req.full_url)
        raise urllib.error.URLError(ssl.SSLEOFError(8, "EOF occurred in violation of protocol"))
    monkeypatch.setattr(images.urllib.request, "urlopen", cut)
    monkeypatch.setattr(images, "_down", {})
    for _ in range(2):
        with pytest.raises(images.ImageError) as e:
            images._get("https://cards.scryfall.io/x.jpg")
        assert e.value.reason == "Scryfall cut the connection"
    assert len(calls) == 1
    with pytest.raises(images.ImageError):  # another host is still asked
        images._get("https://api.scryfall.com/y")
    assert len(calls) == 2


def test_reasons():
    import socket
    import urllib.error
    assert images._why(urllib.error.URLError(socket.gaierror(11001, "x"))).startswith("Scryfall could not be found")
    assert images._why(TimeoutError()) == "Scryfall did not answer in time"
    assert images._answered(404) == "Scryfall has no picture of this card" and images._answered(503) == "Scryfall is having problems"
