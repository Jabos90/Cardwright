"""Checks whether a newer Cardwright has been released.

It asks GitHub for the latest release of REPO (owner/name), once when the app starts (and when
the Options checkbox is ticked). Only that request goes out: it carries nothing about the user,
their collection or their decks. While REPO is None no check is made.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request

from . import __version__

REPO: str | None = "Jabos90/Cardwright"  # None: no check (tests, a build of a fork that wants none)
HEADERS = {"User-Agent": f"Cardwright/{__version__} (update check)", "Accept": "application/vnd.github+json"}

_lock = threading.Lock()
_state: dict = {"checked": 0.0, "latest": None, "url": None, "error": None}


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
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest", headers=HEADERS)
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
        _state.update(latest=str(data.get("tag_name") or "").lstrip("v") or None,
                      url=url if url.startswith(f"https://github.com/{REPO}/") else f"https://github.com/{REPO}/releases",
                      error=None)
    except urllib.error.HTTPError as e:
        if e.code == 404:  # the repository has no release yet: nothing newer
            _state.update(latest=None, url=None, error=None)
        else:
            _state["error"] = f"Could not check for updates: GitHub answered {e.code}"
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
        _state["error"] = f"Could not check for updates: {getattr(e, 'reason', e)}"


def status(enabled: bool) -> dict:
    """What Options shows."""
    latest = _state["latest"] if enabled else None
    return {"current": __version__, "enabled": enabled, "published": REPO is not None,
            "latest": latest, "newer": newer(latest), "url": _state["url"] if newer(latest) else None,
            "error": _state["error"] if enabled else None}
