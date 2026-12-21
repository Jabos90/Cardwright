"""Card images and set icons from Scryfall (permissions 2026-12-15 and 2026-12-16).

Only card ids, names and set codes are sent to Scryfall; nothing about the user. Requests are
spaced 100 ms apart as Scryfall asks, with a plain client name.

Card images and card data go in the cache, which keeps at most `budget` bytes (None: no limit)
and removes the least recently used files first. Set icons are few and tiny, so they go in a
folder of their own (`symbols`) that is never trimmed.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import __version__

API = "https://api.scryfall.com"
HEADERS = {"User-Agent": f"Cardwright/{__version__} (local collection helper)", "Accept": "application/json;q=0.9,*/*;q=0.8"}
GB = 1024**3
_lock = threading.Lock()
_last = 0.0


class ImageError(Exception):
    """`reason`: a short sentence for the page (the message keeps the details)."""

    def __init__(self, message: str, reason: str | None = None):
        super().__init__(message)
        self.reason = reason or message


DOWN_FOR = 30  # seconds a host that could not be reached is not asked again (an answer at once)
_down: dict[str, tuple[float, ImageError]] = {}


def _why(e: BaseException) -> str:
    """Why Scryfall could not be reached, in a few words."""
    r = e.reason if isinstance(e, urllib.error.URLError) else e
    if isinstance(r, socket.gaierror):
        return "Scryfall could not be found (no internet connection?)"
    if isinstance(r, (TimeoutError, socket.timeout)):
        return "Scryfall did not answer in time"
    if isinstance(r, ConnectionRefusedError):
        return "Scryfall refused the connection"
    if isinstance(r, ssl.SSLCertVerificationError):
        return "Scryfall's certificate could not be checked"
    if isinstance(r, (ssl.SSLEOFError, ConnectionResetError, ConnectionAbortedError, http.client.RemoteDisconnected)):
        return "Scryfall cut the connection"
    return "Scryfall not reachable"


def _answered(code: int) -> str:
    if code == 404:
        return "Scryfall has no picture of this card"
    if code == 429:
        return "Scryfall asked for fewer requests\nTry again shortly"
    if code >= 500:
        return "Scryfall is having problems"
    return f"Scryfall refused the request ({code})"


def _get(url: str) -> bytes:
    global _last
    host = urllib.parse.urlsplit(url).hostname or ""
    down = _down.get(host)
    if down and time.monotonic() < down[0]:
        raise down[1]  # failed moments ago: the same answer at once, not another wait
    with _lock:
        wait = 0.1 - (time.monotonic() - _last)
        if wait > 0:
            time.sleep(wait)
        _last = time.monotonic()
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise ImageError(f"Scryfall answered {e.code} for {url}", _answered(e.code)) from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
        err = ImageError(f"Scryfall not reachable: {e}", _why(e))
        _down[host] = (time.monotonic() + DOWN_FOR, err)
        raise err from None


def _get_json(url: str) -> dict:
    """Scryfall's JSON answer; anything else is an ImageError like a failed request."""
    try:
        data = json.loads(_get(url))
    except ValueError:
        raise ImageError(f"Scryfall sent something unreadable for {url}", "Scryfall sent an unexpected answer") from None
    if not isinstance(data, dict):
        raise ImageError(f"Scryfall sent something unexpected for {url}", "Scryfall sent an unexpected answer")
    return data


def _write(p: Path, data: bytes) -> None:
    """Whole or not at all: another request reading the file meanwhile, or a crash, never sees
    half of it."""
    tmp = p.with_name(f"{p.name}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)


_missing: set[str] = set()
_sizes: dict[Path, int] = {}  # cache folder -> its size in bytes, counted once per run, then kept up
_size_lock = threading.Lock()


class Cache:
    def __init__(self, root: Path, symbols: Path, budget: int | None = 5 * GB):
        self.root, self.symbols, self.budget = root, symbols, budget

    def size(self) -> int:
        return sum(f.stat().st_size for f in self.root.rglob("*") if f.is_file()) if self.root.exists() else 0

    def _file(self, kind: str, key: str, ext: str) -> Path:
        d = self.root / kind
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{key}.{ext}"

    def _touch(self, p: Path) -> bytes:
        data = p.read_bytes()
        p.touch()  # mtime = last use, for eviction
        return data

    def _json(self, p: Path) -> dict | None:
        """A kept JSON file, or None if there is none or it cannot be read (it is fetched again)."""
        if not p.exists():
            return None
        try:
            kept = json.loads(self._touch(p))
        except (ValueError, OSError):
            return None
        return kept if isinstance(kept, dict) else None

    def _keep(self, p: Path, data: bytes) -> bytes:
        before = p.stat().st_size if p.exists() else 0
        _write(p, data)
        with _size_lock:
            if self.root in _sizes:
                _sizes[self.root] += len(data) - before
        self._evict(lazy=True)
        return data

    def _evict(self, lazy: bool = False) -> None:
        """Remove the least recently used files until the cache is within its budget. lazy: only
        when the size kept up since the first count says it is over (no walk through the folder)."""
        if self.budget is None or not self.root.exists():
            return
        with _size_lock:
            if lazy and self.root in _sizes and _sizes[self.root] <= self.budget:
                return
            files = []
            for f in self.root.rglob("*"):
                try:
                    if f.is_file():
                        st = f.stat()
                        files.append((st.st_mtime, st.st_size, f))
                except OSError:  # removed meanwhile
                    continue
            total = sum(s for _, s, _ in files)
            for _, size, f in sorted(files):
                if total <= self.budget:
                    break
                f.unlink(missing_ok=True)
                total -= size
            _sizes[self.root] = total

    def card(self, grp_id: int, name: str, printing: tuple[str, str] | None = None) -> dict:
        """Scryfall's card data for an Arena id; else for the printing's set and collector number
        (printings Arena keeps only for styles); else the card name (marked approximate)."""
        p = self._file("cards", str(grp_id), "json")
        kept = self._json(p)
        if kept is not None:
            if not kept.get("approximate") or kept.get("tried_set") or not (printing and printing[0]):
                return kept
            # found by name alone before the set was searched: once more, now searching the set
            self._file("images", str(grp_id), "jpg").unlink(missing_ok=True)
        approximate = False
        try:
            data = _get_json(f"{API}/cards/arena/{grp_id}")
        except ImageError:
            data = None
            if printing and printing[0] and printing[1]:
                try:
                    data = _get_json(f"{API}/cards/{urllib.parse.quote(printing[0].lower())}/{urllib.parse.quote(printing[1])}")
                    if data.get("name", "").split(" // ")[0] != name.split(" // ")[0]:
                        data = None  # set codes differ between Arena and Scryfall: not this card
                except ImageError:
                    data = None
            if data is None and printing and printing[0]:
                # the collector numbers differ (Sun Titan: Arena's FIC #254): the card in that set
                try:
                    found = _get_json(f"{API}/cards/search?" + urllib.parse.urlencode(
                        {"q": f'!"{name.split(" // ")[0]}" set:{printing[0].lower()}', "unique": "prints"}))["data"]
                    data = found[0] if found else None
                except (ImageError, KeyError):
                    data = None
            if data is None:
                data = _get_json(f"{API}/cards/named?" + urllib.parse.urlencode({"exact": name}))
                approximate = True
        faces = data.get("card_faces") or []
        uris = data.get("image_uris") or (faces[0].get("image_uris") if faces else None) or {}
        keep = {"name": data.get("name"), "set": data.get("set"), "set_name": data.get("set_name"),
                "image": uris.get("normal"), "approximate": approximate, "tried_set": True}
        self._keep(p, json.dumps(keep).encode())
        return keep

    def depth_art(self, grp_id: int, name: str, printing: tuple[str, str] | None = None) -> dict:
        """Depth art: Arena draws the card's own art borderless. The closest picture is a
        printing with the same art in a borderless, full-art or extended-art frame (Agent Phil
        Coulson: MSH #402); with none (Beorn the Fierce), the card itself."""
        p = self._file("cards", f"{grp_id}-DA", "json")
        kept = self._json(p)
        if kept is not None:
            return kept
        found = None
        try:
            try:
                base = _get_json(f"{API}/cards/arena/{grp_id}")
            except ImageError:
                if not (printing and printing[0] and printing[1]):
                    raise
                base = _get_json(f"{API}/cards/{urllib.parse.quote(printing[0].lower())}/{urllib.parse.quote(printing[1])}")
            art, oracle = base.get("illustration_id"), base.get("oracle_id")
            if art and oracle:
                prints = _get_json(f"{API}/cards/search?" + urllib.parse.urlencode(
                    {"q": f"oracleid:{oracle} unique:prints", "order": "released"})).get("data") or []

                def kind(c: dict) -> int:  # lower is closer to Arena's borderless look
                    fx = c.get("frame_effects") or []
                    return 0 if c.get("border_color") == "borderless" else 1 if c.get("full_art") else 2 if "extendedart" in fx else 9
                same = [c for c in prints if c.get("illustration_id") == art and kind(c) < 9
                        and (c.get("image_uris") or {}).get("normal")]
                if same:
                    found = min(same, key=lambda c: (kind(c), c.get("set") != base.get("set")))
        except ImageError:
            pass
        keep = {"image": found["image_uris"]["normal"], "set": found.get("set"),
                "number": found.get("collector_number")} if found else {"image": None}
        self._keep(p, json.dumps(keep).encode())
        return keep

    def image(self, grp_id: int, name: str, printing: tuple[str, str] | None = None, depth: bool = False) -> bytes:
        if depth:
            p = self._file("images", f"{grp_id}-DA", "jpg")
            if p.exists():
                return self._touch(p)
            url = self.depth_art(grp_id, name, printing).get("image")
            if url and url.startswith("https://cards.scryfall.io/"):
                return self._keep(p, _get(url))
            # no such printing: the card itself
        p = self._file("images", str(grp_id), "jpg")
        url = self.card(grp_id, name, printing).get("image")  # first: it drops a picture to find again
        if p.exists():
            return self._touch(p)
        if not url or not url.startswith("https://cards.scryfall.io/"):
            raise ImageError(f"no image for {name}", "Scryfall has no picture of this card")
        return self._keep(p, _get(url))

    def set_icon(self, code: str) -> bytes:
        code = code.lower()
        if not code.isalnum():
            raise ImageError("bad set code")
        p = self.symbols / "sets" / f"{code}.svg"
        p.parent.mkdir(parents=True, exist_ok=True)
        old = self.root / "sets" / f"{code}.svg"  # where earlier versions kept it, in the cache
        if not p.exists() and old.exists():
            old.replace(p)
        if p.exists():
            return p.read_bytes()
        if code in _missing:
            raise ImageError(f"no set icon for {code}")
        try:
            data = _get_json(f"{API}/sets/{code}")
        except ImageError:
            # Arena's own code for some sets differs from Scryfall's (DAR is Dominaria, DOM)
            other = self._arena_codes().get(code)
            try:
                data = _get_json(f"{API}/sets/{other}") if other else None
            except ImageError:
                data = None
            if data is None:
                _missing.add(code)  # asked once per run, not on every page load
                raise ImageError(f"no set icon for {code}") from None
        url = data.get("icon_svg_uri") or ""
        if not url.startswith("https://svgs.scryfall.io/"):
            raise ImageError(f"no set icon for {code}")
        data = _get(url)
        _write(p, data)
        return data

    def _arena_codes(self) -> dict[str, str]:
        """Arena set code -> Scryfall set code, from Scryfall's set list (kept a day)."""
        p = self.symbols / "arena-codes.json"

        def kept() -> dict[str, str]:
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        if p.exists() and time.time() - p.stat().st_mtime < 86400:
            return kept()
        try:
            sets = _get_json(f"{API}/sets")["data"]
        except (ImageError, KeyError, ValueError):
            return kept()
        codes = {s["arena_code"].lower(): s["code"] for s in sets if s.get("arena_code") and s["arena_code"].lower() != s["code"]}
        _write(p, json.dumps(codes).encode())
        return codes
