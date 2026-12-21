"""Checks whether a newer Cardwright has been released.

It asks GitHub for the latest release of REPO (owner/name), once when the app starts (and when
the Options checkbox is ticked). Only that request goes out: it carries nothing about the user,
their collection or their decks. While REPO is None no check is made.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

from . import __version__

REPO: str | None = "Jabos90/Cardwright"  # None: no check (tests, a build of a fork that wants none)
# Testing an update on this computer: a fake release served on 127.0.0.1 stands in for GitHub
# (CARDWRIGHT_UPDATE_FEED=http://127.0.0.1:<port>). Anything that is not this computer is ignored.
def _feed(value: str) -> str | None:
    return value.rstrip("/") if re.fullmatch(r"http://127\.0\.0\.1:\d{2,5}/?", value) else None


FEED = _feed(os.environ.get("CARDWRIGHT_UPDATE_FEED", ""))
HEADERS = {"User-Agent": f"Cardwright/{__version__} (update check)", "Accept": "application/vnd.github+json"}

_lock = threading.Lock()
_state: dict = {"checked": 0.0, "done": False, "latest": None, "url": None, "asset": None, "notes": "", "error": None}
NOTES_MAX = 20_000  # characters of release notes kept for the pop-up


def _parse(v: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", v.strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def newer(latest: str | None, current: str = __version__) -> bool:
    a, b = _parse(latest or ""), _parse(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def _fetch(repo: str) -> dict:
    url = f"{FEED}/releases/latest" if FEED else f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def check(force: bool = False) -> None:
    """Ask GitHub, once per run unless forced. Errors are kept, never raised."""
    if REPO is None:
        return
    with _lock:
        if not force and _state["checked"]:
            return
        _state["checked"] = time.time()
    try:
        data = _fetch(REPO)
        url = data.get("html_url") or ""
        latest = str(data.get("tag_name") or "").lstrip("v") or None
        _state.update(latest=latest,
                      url=url if url.startswith(_homes()) else f"https://github.com/{REPO}/releases",
                      asset=_asset(data, latest), notes=str(data.get("body") or "")[:NOTES_MAX], error=None)
    except urllib.error.HTTPError as e:
        if e.code == 404:  # the repository has no release yet: nothing newer
            _state.update(latest=None, url=None, asset=None, error=None)
        else:
            _state["error"] = f"Could not check for updates: GitHub answered {e.code}"
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
        _state["error"] = f"Could not check for updates: {getattr(e, 'reason', e)}"
    finally:
        _state["done"] = True


def _homes() -> tuple[str, ...]:
    """Where a release's page may be: this repository on GitHub (or the local test feed)."""
    return (f"https://github.com/{REPO}/",) + ((f"{FEED}/",) if FEED else ())


def _asset(release: dict, version: str | None) -> dict | None:
    """The release's Cardwright-<version>.zip, if it is there and is this repository's: its
    download address, size and SHA-256 (GitHub lists a digest for assets it has hashed)."""
    for a in release.get("assets") or []:
        url = str(a.get("browser_download_url") or "")
        home = f"{FEED}/download/" if FEED else f"https://github.com/{REPO}/releases/download/"
        if a.get("name") == f"Cardwright-{version}.zip" and url.startswith(home):
            digest = str(a.get("digest") or "")
            return {"url": url, "size": int(a.get("size") or 0),
                    "sha256": digest.removeprefix("sha256:").lower() if digest.startswith("sha256:") else None}
    return None


def status(enabled: bool, dismissed: str | None = None) -> dict:
    """What Options and the update pop-up show. `checked`: the launch check has answered (or is
    off), so the page knows whether to wait for it; `offer`: show the pop-up for this version."""
    from . import paths
    latest = _state["latest"] if enabled else None
    new = newer(latest)
    return {"current": __version__, "enabled": enabled, "published": REPO is not None,
            "checked": not enabled or REPO is None or _state["done"],
            "latest": latest, "newer": new, "url": _state["url"] if new else None,
            "notes": _state.get("notes", "") if new else "",  # the release's notes (Markdown), shown as text
            "installable": bool(new and paths.FROZEN and _state["asset"]),
            "offer": bool(new and latest != dismissed),
            "error": _state["error"] if enabled else None}


def asset() -> dict | None:
    return _state["asset"] if newer(_state["latest"]) else None
