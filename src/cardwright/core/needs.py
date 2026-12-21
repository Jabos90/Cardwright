"""Ownership and missing cards per deck.

Rules:
- Owned is counted by card **name**, summed over all printings (GrpIds) of that name.
- Needed for a deck = max(0, copies in deck - copies owned), over all zones.
- Basic lands and tokens never count as needed.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from ..carddb import CardDB, Rarity
from ..logparse import ZONES, Deck


class NeedsError(Exception):
    """Inputs that would make the result wrong (unknown deck contents, unknown card ids)."""


def owned_by_name(counts: dict[int, int], card_db: CardDB) -> Counter[str]:
    """Copies owned per name. Rebalanced (A-) printings in the collection are left out: Arena
    counts the original's copies for them, and adding both would count a card twice."""
    owned: Counter[str] = Counter()
    for grp_id, n in counts.items():
        card = card_db.by_id.get(grp_id)
        if card is not None and card.is_rebalanced:
            continue
        owned[card_db.canonical_name(grp_id)] += n
    return owned


def deck_copies_by_name(deck: Deck, card_db: CardDB) -> Counter[str]:
    if deck.zones is None:
        raise NeedsError(f"contents of deck {deck.name!r} are unknown")
    wanted: Counter[str] = Counter()
    for zone in ZONES:
        for grp_id, n in deck.zones[zone].items():
            card = card_db.get(grp_id)
            if card.is_token or card.rarity == Rarity.BASIC_LAND:
                continue
            wanted[card_db.canonical_name(grp_id)] += n
    return wanted


@dataclass(frozen=True, slots=True)
class DeckNeeds:
    deck: Deck
    missing: dict[str, int]  # card name -> copies missing

    @property
    def missing_copies(self) -> int:
        return sum(self.missing.values())

    @property
    def missing_cards(self) -> int:
        return len(self.missing)


def deck_needs(deck: Deck, owned: Counter[str], card_db: CardDB) -> DeckNeeds:
    wanted = deck_copies_by_name(deck, card_db)
    missing = {name: n - owned[name] for name, n in wanted.items() if n > owned[name]}
    return DeckNeeds(deck, dict(sorted(missing.items())))
