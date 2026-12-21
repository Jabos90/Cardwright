"""Card names from other sites (EDHREC) matched against Arena and the user's collection.

A name is "absent" when no collectible card of that name is in Arena's card database (the
database also holds cards Arena never sells, which its log lists as non-collectible, e.g. Sol
Ring), "owned" when the user owns at least one copy of any printing, else "missing".
Names are compared loosely: case, accents,
curly quotes and spacing are ignored, double-faced and split cards match on the full name or the
front face, and Alchemy's rebalanced "A-" prefix is dropped (owning a card covers its A- version).
"""

from __future__ import annotations

import unicodedata

from ..carddb import CardDB


def norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", name)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = " ".join(s.split()).casefold()
    if s.startswith("a-") and len(s) > 2:
        s = s[2:]
    return s


def _keys(name: str) -> list[str]:
    """The full name and, for 'A // B', the front face."""
    keys = [norm(name)]
    if "//" in name:
        keys.append(norm(name.split("//", 1)[0]))
    return keys


class NameIndex:
    def __init__(self, card_db: CardDB, owned_by_name: dict[str, int], non_collectible: set[int] = frozenset(),
                 banned: set[str] = frozenset(), banned_commander: set[str] = frozenset()):
        self.banned = {k for name in banned for k in _keys(name)}
        self.banned_commander = {k for name in banned_commander for k in _keys(name)}
        self.arena: set[str] = set()
        for name, cards in card_db.by_name.items():
            if name and any(not c.is_token and c.grp_id not in non_collectible for c in cards):
                self.arena.update(_keys(name))
        self.owned: dict[str, int] = {}
        for name, n in owned_by_name.items():
            if n > 0 and name:
                for k in _keys(name):
                    self.owned[k] = max(self.owned.get(k, 0), n)

    def status(self, name: str) -> dict:
        """status: owned / missing / absent; banned: banned in Brawl on Arena; banned_commander:
        may not be the commander in Ranked Brawl."""
        keys = _keys(name)
        flags = {"banned": any(k in self.banned for k in keys),
                 "banned_commander": any(k in self.banned_commander for k in keys)}
        copies = max((self.owned.get(k, 0) for k in keys), default=0)
        if copies:
            return {"status": "owned", "copies": copies, **flags}
        if any(k in self.arena for k in keys):
            return {"status": "missing", "copies": 0, **flags}
        return {"status": "absent", "copies": 0, "banned": False, "banned_commander": False}
