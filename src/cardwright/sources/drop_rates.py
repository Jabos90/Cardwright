"""Each set's mythic rate from Wizards' official MTG Arena drop-rate page (permission 2026-12-18).

Read-only; nothing about the user is sent. The page is read only when a set on sale has no stored
rate: at once when that set is new, then at most daily until the page lists it. Meanwhile, and
whenever the page cannot be read, the set uses FALLBACK.

Page layout (2026-12-18): "Rares may upgrade to a mythic rare:" then blocks "At a rate of
approximately 1:N for Sets: <set name>, <set name>, ..." (a set name may sit in a link, and some
blocks say "for <name>" without "Sets:"). The names are the sets' English names, which are matched
to Arena's own set names (Raw_ClientLocalization), never guessed.
"""

from __future__ import annotations

import html
import json
import re
import time
import urllib.request
from datetime import datetime, timezone

URL = "https://magic.wizards.com/en/mtgarena/drop-rates"
HEADERS = {"User-Agent": "Cardwright/0.1 (local collection helper)", "Accept": "text/html"}
RETRY_EVERY = 86400  # a set on sale the page does not list yet: daily
# 1 in 7 packs: the rate Wizards gives for most sets since Kaladesh Remastered (2020)
FALLBACK = 7.0

_BLOCK = re.compile(r"At a rate of approximately 1\s*:\s*([\d.]+)\s+for\s+(?:Sets\s*:)?(.*?)(?=At a rate of approximately|"
                    r"\b1 Mystical Archive|\bEach Mythic Booster|$)", re.S | re.I)


class DropRatePageError(Exception):
    """The page could not be read with confidence (layout changed, or nothing found)."""


def norm(name: str) -> str:
    """A set name reduced for matching: no brand prefix, marks, punctuation or leading "the"."""
    s = html.unescape(name).replace("ᵀᴹ", "").replace("™", "").replace("®", "")
    s = re.sub(r"(?i)^\s*magic:?\s*the\s+gathering\s*[|:—–-]*\s*", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    return re.sub(r"^the ", "", s)


def parse(page: str) -> dict[str, float]:
    """Set name (normalised) -> packs per mythic, from the page. The page holds the list more than
    once (2026-12-18: twice, each with a few sets the other lacks): they are combined, and a set
    the copies disagree on is left out, so it falls back rather than using a guess (rule 5)."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<script.*?</script>|<style.*?</style>", " ", page)))
    text = re.sub(r"\s+", " ", text)
    starts = [m.start() for m in re.finditer("Rares may upgrade to a mythic rare", text)]
    if not starts:
        raise DropRatePageError("the mythic rates were not found: the page layout may have changed")
    found: dict[str, set[float]] = {}
    for i, start in enumerate(starts):
        for rate, names in _BLOCK.findall(text[start:starts[i + 1] if i + 1 < len(starts) else len(text)]):
            for name in re.split(r"\s*,\s*", names.strip().rstrip(".")):
                key = norm(name)
                if key and len(key) < 60:
                    found.setdefault(key, set()).add(float(rate))
    out = {k: next(iter(v)) for k, v in found.items() if len(v) == 1}
    if len(out) < 10:
        raise DropRatePageError(f"only {len(out)} sets found: the page layout may have changed")
    return out


def fetch() -> str:
    req = urllib.request.Request(URL, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def match(page_rates: dict[str, float], set_names: dict[str, list[str]]) -> dict[str, float]:
    """Set code -> packs per mythic, for the codes whose Arena name (any of them) is on the page."""
    out = {}
    for code, names in set_names.items():
        for n in names:
            if norm(n) in page_rates:
                out[code] = page_rates[norm(n)]
                break
    return out


def missing(codes: set[str], stored: dict | None) -> list[str]:
    return sorted(codes - set((stored or {}).get("rates") or {}))


def due(codes: set[str], stored: dict | None, now: float | None = None) -> bool:
    """Read only when a set on sale has no stored rate: at once when that is new, then daily."""
    gap = missing(codes, stored)
    if not gap:
        return False
    if not stored or not stored.get("fetched_at") or gap != stored.get("checked_for"):
        return True
    age = (now or time.time()) - datetime.fromisoformat(stored["fetched_at"]).timestamp()
    return age >= RETRY_EVERY


def refresh(codes: set[str], set_names: dict[str, list[str]], stored: dict | None) -> dict:
    rates = {**((stored or {}).get("rates") or {}), **match(parse(fetch()), set_names)}
    data = {"fetched_at": datetime.now(timezone.utc).isoformat(), "source": URL, "rates": rates, "error": None}
    data["checked_for"] = missing(codes, data)
    return data


def dumps(data: dict) -> str:
    return json.dumps(data, separators=(",", ":"))
