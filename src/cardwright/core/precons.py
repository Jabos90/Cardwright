"""Precon decks in History (docs/plan-inventory-updates.md). No precon has been bought yet, so
this is built on what is expected and checked when one happens:

- A new precon deck in Arena's deck list (one not seen before) is recorded with its deck list,
  when it was seen, and a cleaned excerpt of the log (enough to redo History if this is wrong).
- Seen while still in the Store, Cardwright scans at once: the precon is a scan of its own.
  Seen only after the Store was left, the Store's scan holds the precon and anything else
  bought; the precon's cards are then split from it.

A precon always gets its own History entry, never mixed with other things (the user's rule).
Prices are not in the log: when one scan holds both, gems and vault progress go with the precon,
gold with the rest (a precon costs gems; vault progress comes from its copies past four).
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from ..carddb import CardDB, Rarity
from .cosmetics import bought_title, received_title
from .history import plain_title

# where the precon's cards can be, from the moment its deck was seen: the Store's scan just
# before (left the Store, then the deck list came) or the precon's own scan just after
BEFORE, AFTER = timedelta(minutes=10), timedelta(minutes=2)


def new_precons(decks: dict, known: list[str] | None) -> tuple[list, set[str]]:
    """(precon decks not seen before, every precon id seen). With nothing known (the first
    start), none is new: the precons already there are not purchases."""
    ids = {d.deck_id for d in decks.values() if d.is_precon}
    if known is None:
        return [], ids
    return [decks[i] for i in sorted(ids - set(known))], ids | set(known)


def grant(deck, seen_at: str, excerpt: str | None) -> dict:
    """What is kept of a new precon (in the database, for good)."""
    zones = None if deck.zones is None else {z: {str(g): n for g, n in c.items()} for z, c in deck.zones.items()}
    return {"deck_id": deck.deck_id, "name": deck.name, "loc_key": deck.loc_key, "seen_at": seen_at,
            "zones": zones, "excerpt": excerpt}


def copies(g: dict, card_db: CardDB) -> Counter[str]:
    """The precon's cards by name (basic lands and tokens left out, as in a pack)."""
    out: Counter[str] = Counter()
    for zone in (g.get("zones") or {}).values():
        for grp, n in zone.items():
            card = card_db.by_id.get(int(grp))
            if card is None or card.is_token or card.rarity == Rarity.BASIC_LAND:
                continue
            out[card_db.canonical_name(int(grp))] += n
    return out


def _when(at: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(at) if at else None
    except ValueError:
        return None


def _other_things(e: dict) -> bool:
    return bool(e.get("cards") or e.get("opened") or e.get("packs") or e.get("wildcards")
                or e.get("jump_in") or e.get("event") or e.get("cosmetics"))


def place(entries: list[dict], grants: list[dict], card_db: CardDB, name_of) -> list[dict]:
    """Run after cosmetics.place (a style bought with it must count as another thing). Give each precon its own entry: the entry holding its cards becomes the precon's, or,
    when it holds other things too, the precon's cards (and gems and vault) move to an entry
    of their own. `name_of(grant)`: the precon's display name. Returns the entries."""
    for g in sorted(grants, key=lambda g: g["seen_at"] or ""):
        seen = _when(g["seen_at"])
        want = copies(g, card_db)
        if seen is None or not want:
            continue  # contents unknown: History stays as the scans say
        near = [e for e in entries if not e.get("baseline") and not e.get("precon") and _when(e["at"])
                and seen - BEFORE <= _when(e["at"]) <= seen + AFTER
                and any(c["name"] in want and c["delta"] > 0 for c in e.get("cards", []))]
        if not near:
            continue
        e = min(near, key=lambda e: abs(_when(e["at"]) - seen))
        mine, rest = [], []
        left = Counter(want)
        for c in e.get("cards", []):
            take = min(c["delta"], left[c["name"]]) if c["delta"] > 0 else 0
            if take:
                mine.append({**c, "delta": take})
                left[c["name"]] -= take
            if c["delta"] - take:
                rest.append({**c, "delta": c["delta"] - take})
        name = name_of(g)
        e["cards"] = rest
        if not _other_things(e):  # a scan of its own: the whole entry is the precon's
            e["cards"] = mine
            e["precon"] = {"name": name, "deck_id": g["deck_id"]}
            e["title"] = f"{'Bought' if (e.get('gems') or 0) < 0 or (e.get('gold') or 0) < 0 else 'Received'} '{name}' Precon"
            continue
        p = {"id": None, "at": e["at"], "trigger": "Precon", "cards": mine, "packs": [], "wildcards": {},
             "gold": 0, "gems": min(e.get("gems") or 0, 0), "vault": max(e.get("vault") or 0, 0),
             "vault_total": e.get("vault_total"), "precon": {"name": name, "deck_id": g["deck_id"]}}
        p["title"] = f"{'Bought' if p['gems'] < 0 else 'Received'} '{name}' Precon"
        e["gems"] = (e.get("gems") or 0) - p["gems"]
        e["vault"] = (e.get("vault") or 0) - p["vault"]
        e["duplicates"] = {}  # vault progress went with the precon
        if not (e.get("opened") or e.get("packs") or e.get("jump_in") or e.get("event")):
            # the title said what the scan held, precon included: say it again for the rest
            e["title"] = plain_title(e["cards"], e.get("wildcards") or {})
            if e.get("cosmetics"):
                e["title"] = bought_title(e) or received_title(e["cards"], e["cosmetics"]) or e["title"]
        entries.append(p)
    entries.sort(key=lambda e: e["at"] or "")
    return entries
