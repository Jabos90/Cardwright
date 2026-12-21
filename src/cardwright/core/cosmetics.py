"""Cosmetics in History: styles, sleeves, avatars, pets, emotes and titles. The log has the full
list with some inventory updates and what each claimed prize granted; every collection scan reads
the owned list from memory too (store purchases are not logged). New ones are found by comparing
lists and placed here:
an event prize joins its event's entry, another one joins the change made at the same moment,
and anything else gets an entry of its own."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from ..carddb import CardDB
from .history import RARITY_NAMES, is_plain

KIND_LABEL = {"style": "Style", "sleeve": "Sleeve", "avatar": "Avatar", "pet": "Pet", "emote": "Emote", "title": "Title"}
NEAR = (timedelta(seconds=-60), timedelta(minutes=10))  # a scan follows the log line it reacts to


def learn(known: set[str] | None, snapshots: list, gains: dict[str, dict], sources: dict[str, str]) -> set[str]:
    """New cosmetics in the log's lists, in order. The first list ever seen is the starting
    point (nothing in it counts as new). Returns the keys known now; `gains` is filled in."""
    for at, snap in snapshots:
        if known is None:
            known = set(snap)
            continue
        for key in snap.keys() - known:
            gains.setdefault(key, {**snap[key], "key": key, "at": at, "source": sources.get(key)})
        known |= snap.keys()
    for key, source in sources.items():  # a source named better since (the achievement it came from)
        if key in gains and source.startswith("Achievement:") and gains[key].get("source") != source:
            gains[key]["source"] = source
    return known or set()


def item(gain: dict, card_db: CardDB, labels) -> dict:
    """A History line for a cosmetic. A style is named after its card (hover shows the card)."""
    out = {"cosmetic": KIND_LABEL.get(gain["kind"], gain["kind"].title()), "delta": 1, "owned": None, "new": False}
    if gain["kind"] == "style":
        cards = [c for c in card_db.by_id.values() if c.art_id == gain.get("art_id")]
        if cards:
            c = min(cards, key=lambda c: (not c.is_primary, c.grp_id))
            look = style_printing(c, gain.get("variant"), card_db) or c
            # name and rarity from the card; set and hover image from the style's own printing
            depth = look is c and str(gain.get("variant") or "").endswith("DA")
            return {**out, **({"style": "DA"} if depth else {}), "grp_id": look.grp_id, "name": card_db.canonical_name(c.grp_id), "set": look.set_code,
                    "rarity": RARITY_NAMES.get(int(c.rarity), "special")}
    return {**out, "grp_id": None, "name": labels.cosmetic(gain), "set": pet_set(gain, card_db),
            "rarity": pet_rarity(gain) or "special"}


def pet_set(gain: dict, card_db: CardDB) -> str:
    """The set a pet's id starts with ("TRK_Mastery_Companion.Level3": Star Trek), when the card
    database knows that set; else ""."""
    code = str(gain.get("id") or "").split("_")[0] if gain.get("kind") == "pet" else ""
    return code if code and any(c.set_code == code for c in card_db.by_id.values()) else ""


def pet_rarity(gain: dict) -> str | None:
    """A mastery pet's rarity, which no file Cardwright reads holds: as Arena shows them (seen by the
    user, 2026-12-20, in six sets), the first form is uncommon and every later form rare. Other pets: unknown."""
    m = re.search(r"_Mastery_Companion\.Level(\d+)$", str(gain.get("id") or "")) if gain.get("kind") == "pet" else None
    return ("uncommon" if m.group(1) == "1" else "rare") if m else None


def style_printing(base, variant: str | None, card_db: CardDB):
    """The printing that shows a style ("FF" on Howlsquad Heavy is DFT #342): from Arena's
    alt-printing tables, else another printing of the card whose style codes include it."""
    if not variant:
        return None
    exact = card_db.style_printing(base.grp_id, variant)
    if exact in card_db.by_id:
        return card_db.by_id[exact]
    variant = variant.removesuffix("_DA").removeprefix("DA_")  # depth art on another style: that style
    if variant == "DA":
        return None  # depth art on the card's own art
    found = [c for c in card_db.by_id.values() if c.title_id == base.title_id and c.grp_id != base.grp_id
             and variant in c.styles.split(",")]
    return min(found, key=lambda c: (c.set_code != base.set_code, len(c.styles.split(",")), c.grp_id)) if found else None


def received_title(cards: list[dict], cosmetics: list[dict]) -> str | None:
    """ "Received 1 card and 1 style" when only things were gained; None otherwise."""
    if any(c["delta"] < 0 for c in cards):
        return None
    parts, n_cards = [], sum(c["delta"] for c in cards)
    if n_cards:
        parts.append(f"{n_cards} card{'s' if n_cards != 1 else ''}")
    kinds: dict[str, int] = {}
    for c in cosmetics:
        kinds[c["cosmetic"].lower()] = kinds.get(c["cosmetic"].lower(), 0) + 1
    parts += [f"{n} {k}{'s' if n != 1 else ''}" for k, n in kinds.items()]
    if not parts:
        return None
    # one kind: "Received 2 styles"; several: "Received 5 items" (each is listed below)
    return "Received " + (parts[0] if len(parts) == 1 else _plural(n_cards + len(cosmetics), "item"))


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n != 1 else ''}"


def bought_title(e: dict) -> str | None:
    """For an entry that spent gold or gems and gained cosmetics (store purchases are not logged:
    the scan after leaving the Store sees both): "Bought 2 styles" for one kind, "Bought 5 items"
    for several (each is listed below); packs bought count with them. None when the entry spent
    nothing, or holds something else ("Opened 1 pack"): never one entry for two things."""
    if not ((e.get("gold") or 0) < 0 or (e.get("gems") or 0) < 0) or not e.get("cosmetics"):
        return None
    parts = [p for p in (e.get("title") or "").split(" · ") if p and not is_plain(p)]
    if any(not p.startswith("Bought ") for p in parts):
        return None
    packs = 0
    for p in list(parts):
        if p.startswith("Bought "):
            packs += int(p.split()[1])
            parts.remove(p)
    kinds: dict[str, int] = {}
    if packs:
        kinds["pack"] = packs
    for c in e["cosmetics"]:
        kinds[c["cosmetic"].lower()] = kinds.get(c["cosmetic"].lower(), 0) + 1
    (k, n), = kinds.items() if len(kinds) == 1 else [("item", sum(kinds.values()))]
    return "Bought " + _plural(n, k)


def _when(at: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(at) if at else None
    except ValueError:
        return None


def _takes_cosmetic(e: dict) -> bool:
    """Whether a new style or sleeve may join this entry: one of things received, or a purchase
    (the Store scan sees the gold spent and what it bought). Anything else, it gets its own."""
    if e.get("event") or e.get("jump_in") or e.get("opened") or e.get("precon") or e.get("daily_win"):
        return False
    t = e.get("title")
    return is_plain(t) or (t or "").startswith("Bought ")


# what every History entry has (the page reads all of these), for an entry made here
_EMPTY = {"id": None, "cards": [], "packs": [], "wildcards": {}, "gold": 0, "gems": 0, "vault": 0}


def place(entries: list[dict], gains: list[dict], claims: list[dict], by_course: dict, card_db: CardDB, labels) -> list[dict]:
    """Put each new cosmetic into History; returns the entries (new ones added, in time order).
    `by_course`: course id -> the event's entry (from events.annotate)."""
    claim_of = {k: c for c in claims for k in c.get("cosmetics", [])}
    for gain in sorted(gains, key=lambda g: g["at"] or ""):
        line = item(gain, card_db, labels)
        claim = claim_of.get(gain["key"])
        if claim:
            home = by_course.get(claim["course"])
            if home is None:  # a prize of only cosmetics, before any other: the event's entry
                home = by_course[claim["course"]] = {
                    **_EMPTY, "at": claim["at"] or gain["at"], "trigger": "EventClaimPrize",
                    "title": f"Played '{labels.event(claim['event'])}'",
                    "event": {"name": labels.event(claim["event"]), "prizes": [], "wins": claim["wins"], "losses": claim["losses"]}}
                entries.append(home)
            home["event"]["prizes"].append(line)
            ev = home["event"]
            ev["wins"], ev["losses"] = max(ev["wins"], claim["wins"]), max(ev["losses"], claim["losses"])
            continue
        source = gain.get("source") or ""
        if source.startswith("Achievement:") or source == "AccumulativePayoutNode":
            # an achievement's reward: an entry of its own, named after the achievement
            e = next((e for e in entries if e.get("achievement") == source), None)
            if e is None:
                graph, _, node = source.removeprefix("Achievement:").partition(":")
                name = labels.achievement(graph, node) if node else None
                e = {**_EMPTY, "at": gain["at"], "trigger": "Achievement", "achievement": source,
                     "title": f"Achievement: {name}" if name else "Achievement reward"}
                entries.append(e)
            e.setdefault("cosmetics", []).append(line)
            continue
        at = _when(gain["at"])
        near = [e for e in entries if not e.get("baseline") and at and _when(e["at"]) and _takes_cosmetic(e)
                and NEAR[0] <= _when(e["at"]) - at <= NEAR[1]]
        if near:
            e = min(near, key=lambda e: abs(_when(e["at"]) - at))
        else:
            e = {**_EMPTY, "at": gain["at"], "trigger": gain.get("source") or "log", "title": None}
            entries.append(e)
        e.setdefault("cosmetics", []).append(line)
        if not e.get("event"):
            e["title"] = bought_title(e) or (received_title(e.get("cards", []), e["cosmetics"]) if is_plain(e.get("title"))
                                             else None) or e["title"] or "Collection changed"
    entries.sort(key=lambda e: e["at"] or "")
    return entries
