"""Jump In! packet lists from MTGABuddy (permission 2026-12-17).

Wizards stopped publishing packet lists after Foundations, and Arena keeps a packet's cards on
the server until it is picked, so MTGABuddy's page (put together from runs) is the only full
source. Read-only; nothing about the user is sent. The page is read strictly: every packet must
have its name, set, colours and card count, and a packet whose odds do not add up is marked
incomplete rather than guessed at (rule 5). Cards carry their Arena id (`id=` in the image
link), so they map to the card database exactly.

Page layout (2026-12-17): one `<div class="row pack ..." data-colors="W,R" data-set-code="EOE">`
per packet with an `<h2>` name, a "Card count" box, a card list (each card with its % and a
link holding its Arena id) and a "Random slots" table (one `<tr>` per slot, its choices with %).
"""

from __future__ import annotations

import html
import json
import re
import time
import urllib.request
from datetime import datetime, timezone

URL = "https://mtgabuddy.com/en/jump-in-packet-list"
HEADERS = {"User-Agent": "Cardwright/0.1 (local collection helper)", "Accept": "text/html"}
RETRY_EVERY = 86400  # a packet missing or incomplete, and the page not updated yet: daily

_PACK = re.compile(r'<div class="row pack [^"]*"[^>]*\bdata-colors="([^"]*)"[^>]*\bdata-set-code="([^"]*)"')
_NAME = re.compile(r"<h2>\s*(.*?)\s*</h2>", re.S)
_COUNT = re.compile(r"<h3[^>]*>\s*Card count\s*</h3>\s*(\d+)", re.S)
_THEME = re.compile(r"<h3[^>]*>\s*Theme\s*</h3>\s*([^<]*?)\s*<", re.S)
# a card: its drop rate, then (after the rarity icon) the link with its Arena id and name
_CARD = re.compile(r'class="card-drop-rate"[^>]*>\s*(\d+)\s*<small>%</small>.*?'
                   r'ss-(common|uncommon|rare|mythic)\b.*?'
                   r'data-image="[^"]*?\bid=(\d+)[^"]*"[^>]*>\s*(.*?)\s*</a>', re.S)


class PacketPageError(Exception):
    """The page could not be read with confidence (layout changed, or nothing found)."""


def _cards(segment: str) -> list[dict]:
    return [{"grp_id": int(g), "name": html.unescape(n), "pct": int(p), "rarity": r}
            for p, r, g, n in _CARD.findall(segment)]


def parse(page: str) -> list[dict]:
    """Every packet on the page: name, set, colours, card count, cards (with their %) and random
    slots (each a list of choices). `problems` lists what does not add up; `complete` is False
    then."""
    starts = [m.start() for m in _PACK.finditer(page)]
    if not starts:
        raise PacketPageError("no packets found: the page layout may have changed")
    packets = []
    for i, start in enumerate(starts):
        block = page[start:starts[i + 1] if i + 1 < len(starts) else len(page)]
        head = _PACK.match(block)
        name, count = _NAME.search(block), _COUNT.search(block)
        if not (head and name and count):
            raise PacketPageError(f"packet {i + 1}: name, set or card count missing: the page layout may have changed")
        colors = "".join(c for c in "WUBRG" if c in head.group(1).split(","))
        theme = _THEME.search(block)
        # the card list: from the "Card count" box to "Random slots" (or the end of the packet)
        rand = block.find("Random slots")
        listed = _cards(block[count.end():rand if rand >= 0 else len(block)])
        slots = [_cards(row) for row in re.split(r"<tr\b", block[rand:])[1:]] if rand >= 0 else []
        slots = [s for s in slots if s]
        problems = []
        total = sum(c["pct"] for c in listed)
        if not listed:
            problems.append("no cards listed")
        elif abs(total - 100 * int(count.group(1))) > len(listed):  # allow rounding per card
            problems.append(f"the cards' odds add up to {total / 100:g} cards, the page says {count.group(1)}")
        for n, s in enumerate(slots, 1):
            if abs(sum(c["pct"] for c in s) - 100) > len(s):
                problems.append(f"random slot {n}: odds add up to {sum(c['pct'] for c in s)}%")
        in_list = {c["grp_id"] for c in listed}
        if any(c["grp_id"] not in in_list for s in slots for c in s):
            problems.append("a random slot names a card missing from the card list")
        if any(c["pct"] < 100 for c in listed) and not slots:
            problems.append("cards with odds below 100% but no random slots")
        packets.append({
            "name": html.unescape(name.group(1)).strip(), "set": head.group(2).upper(), "colors": colors,
            "theme": html.unescape(theme.group(1)).strip() if theme else "", "count": int(count.group(1)),
            "cards": listed, "slots": slots, "problems": problems, "complete": not problems,
        })
    return packets


def fetch() -> str:
    req = urllib.request.Request(URL, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def mismatch(arena_names: dict[tuple[str, str], str], stored: dict | None) -> list[str]:
    """What the stored lists lack, found locally: packets Arena's text names that are not on the
    page (in a set the page covers, or in a set Arena added after the first read), and lists that
    do not add up. Empty when every packet Arena has is known and complete. Sets Arena named
    before the first read and the page never covered (the Marvel event, retired pools) are not
    Jump In! packets and are left out."""
    if not stored or not stored.get("packets"):
        return ["no packet lists yet"]
    on_page = {(p["set"], p["name"].upper()) for p in stored["packets"]}
    page_sets = {p["set"] for p in stored["packets"]}
    known_sets = set(stored.get("arena_sets") or ())
    out = [f"{arena_names[k]} ({k[0]}): not listed" for k in sorted(arena_names)
           if k not in on_page and (k[0] in page_sets or k[0] not in known_sets)]
    out += [f"{p.get('display') or p['name'].title()} ({p['set']}): incomplete"
            for p in stored["packets"] if not p["complete"]]
    return out


def due(arena_names: dict[tuple[str, str], str], stored: dict | None, now: float | None = None) -> bool:
    """Read the page only when the lists and Arena disagree: at once when the disagreement is new
    (Arena added a packet), then daily until they match again. Never while they match."""
    if not stored or not stored.get("fetched_at"):
        return True
    gap = mismatch(arena_names, stored)
    if not gap:
        return False
    if gap != stored.get("checked_for"):
        return True
    age = (now or time.time()) - datetime.fromisoformat(stored["fetched_at"]).timestamp()
    return age >= RETRY_EVERY


def refresh(arena_names: dict[tuple[str, str], str], stored: dict | None) -> dict:
    """Read the page. `arena_names`: (set, NAME in capitals) -> display name, from the client's
    text. The sets Arena names at the first read are remembered, so a set added later counts."""
    packets = parse(fetch())
    for p in packets:
        p["display"] = arena_names.get((p["set"], p["name"].upper()), p["name"].title())
    known_sets = set((stored or {}).get("arena_sets") or {s for s, _ in arena_names})
    data = {"fetched_at": datetime.now(timezone.utc).isoformat(), "source": URL, "packets": packets,
            "arena_sets": sorted(known_sets | {p["set"] for p in packets}), "error": None}
    data["checked_for"] = mismatch(arena_names, data)
    return data


def dumps(data: dict) -> str:
    return json.dumps(data, separators=(",", ":"))
