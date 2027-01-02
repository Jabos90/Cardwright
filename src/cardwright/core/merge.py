"""History entries that belong together, shown as one (the user's rules, 2027-01-02). Only entries
next to each other are merged, and only for showing: the stored records stay as they are.

- Packs bought or gained and then opened, exactly those: one "Opened N packs", however long after.
- Two of the same kind ("Crafted 4 cards" and "Crafted 1 card"): one with both, when they are at
  most CLOSE apart or of the same day.

Runs of daily wins have their own rules (dailywins.merge). Achievements, events, drafts and
precons are never merged: each has a name of its own."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta

from .cosmetics import KIND_LABEL

CLOSE = timedelta(minutes=15)  # no further apart: one entry, its parts not told apart either
_KIND = re.compile(rf"(Crafted|Opened|Bought|Gained|Received) (\d+) (card|pack|item|{'|'.join(KIND_LABEL)})s?")
_OWN = ("jump_in", "event", "draft", "daily_win", "achievement", "precon", "baseline", "error")


def _kind(title: str | None) -> tuple[str, int, str] | None:
    """("Crafted", 4, "card") for "Crafted 4 cards"; None for a title that is not merged."""
    m = _KIND.fullmatch(title or "")
    return (m[1], int(m[2]), m[3]) if m else None


def _title(verb: str, n: int, what: str) -> str:
    return f"{verb} {n} {what}{'s' if n != 1 else ''}"


def _at(e: dict) -> datetime:
    return datetime.fromisoformat(e["at"].replace("Z", "+00:00")).astimezone()  # this PC's time, for the day


def merged(*entries: dict) -> dict:
    """{"merged": the entries one History entry was made from, each with its time and title}, for
    the tooltip on its time. Two of a kind at most CLOSE apart count as one; when that leaves only
    one, there is nothing to tell apart."""
    out: list[dict] = []
    for m in (m for e in entries for m in e.get("merged") or [{"at": e["at"], "title": e["title"]}]):
        a, b = _kind(out[-1]["title"]) if out else None, _kind(m["title"])
        if a and b and (a[0], a[2]) == (b[0], b[2]) and _at(m) - _at(out[-1]) <= CLOSE:
            out[-1] = {"at": m["at"], "title": _title(a[0], a[1] + b[1], a[2])}
        else:
            out.append(m)
    return {"merged": out if len(out) > 1 else None}


def _with_src(e: dict, cards: list[dict]) -> list[dict]:
    """Each card with the change it came with, so whether a deck needed it is judged as before."""
    src = {"id": e.get("id"), "at": e["at"], "since": e.get("since")}
    return [{"src": src, **c} for c in cards]


def join(a: dict, b: dict, title: str) -> dict:
    """One entry holding everything of both, at the later one's time."""
    def total(key: str) -> dict:
        n = Counter(a.get(key) or {})
        n.update(b.get(key) or {})
        return {k: v for k, v in n.items() if v}
    packs: dict[tuple, dict] = {}
    for p in (a.get("packs") or []) + (b.get("packs") or []):
        k = (p.get("collation_id"), p["set"])
        packs[k] = {**p, "delta": p["delta"] + (packs[k]["delta"] if k in packs else 0)}
    return {**b, **merged(a, b), "title": title, "packs": list(packs.values()),
            "cards": _with_src(a, a.get("cards") or []) + _with_src(b, b.get("cards") or []),
            "opened": [{**p, "cards": _with_src(e, p["cards"])} for e in (a, b) for p in e.get("opened") or []],
            "cosmetics": (a.get("cosmetics") or []) + (b.get("cosmetics") or []),
            "wildcards": total("wildcards"), "duplicates": total("duplicates"),
            "gold": (a.get("gold") or 0) + (b.get("gold") or 0), "gems": (a.get("gems") or 0) + (b.get("gems") or 0),
            "vault": round((a.get("vault") or 0) + (b.get("vault") or 0), 2)}


def _sets(packs: list[dict]) -> Counter:
    n = Counter()
    for p in packs:
        n[p["set"]] += p.get("delta", 1)
    return n


def _opened_right_away(a: dict, b: dict) -> bool:
    """`a` got exactly the packs `b` opened (those `b` already says it got aside)."""
    got, opened = _kind(a.get("title")), _kind(b.get("title"))
    if not got or got[0] not in ("Bought", "Gained") or got[2] != "pack" or not opened or opened[0] != "Opened":
        return False
    if any(a.get(k) for k in ("cards", "opened", "wildcards", "vault", "cosmetics")):
        return False
    left = _sets(b.get("opened") or [])
    left.subtract(_sets(b.get("packs") or []))
    left = {s: n for s, n in left.items() if n}
    return bool(left) and all(left) and left == dict(_sets(a["packs"]))  # an unknown set proves nothing


def _same_kind(a: dict, b: dict) -> str | None:
    """The title of both together, when they are of one kind and close enough."""
    x, y = _kind(a.get("title")), _kind(b.get("title"))
    if not x or not y or (x[0], x[2]) != (y[0], y[2]):
        return None
    if _at(b) - _at(a) > CLOSE and _at(a).date() != _at(b).date():
        return None
    return _title(x[0], x[1] + y[1], x[2])


def merge(entries: list[dict]) -> list[dict]:
    """The entries (oldest first) with those that belong together merged, until none are left: two
    "Opened" entries that each took in their purchase become one as well."""
    while True:
        before = len(entries)
        for rule in (lambda a, b: b["title"] if _opened_right_away(a, b) else None, _same_kind):
            out: list[dict] = []
            for e in entries:
                last = out[-1] if out else None
                title = None
                if last and not any(x.get(k) for x in (last, e) for k in _OWN):
                    title = rule(last, e)
                if title:
                    out[-1] = join(last, e, title)
                else:
                    out.append(e)
            entries = out
        if len(entries) == before:
            return entries
