"""Wildcard Helper: what to craft first to finish the most decks.

See docs/plan-wildcard-helper.md for the rules and why they were chosen.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from ..carddb import CardDB, Rarity
from ..logparse import Deck
from .needs import DeckNeeds, deck_needs

CRAFT_RARITIES = (Rarity.COMMON, Rarity.UNCOMMON, Rarity.RARE, Rarity.MYTHIC)
RARITY_KEY = {Rarity.COMMON: "common", Rarity.UNCOMMON: "uncommon", Rarity.RARE: "rare", Rarity.MYTHIC: "mythic"}


def craft_rarity(name: str, card_db: CardDB, non_craftable: set[int]) -> Rarity | None:
    """Lowest rarity among the name's craftable printings; None if no printing can be crafted."""
    rarities = [c.rarity for c in card_db.by_name.get(name, ())
                if c.is_primary and not c.is_token and c.grp_id not in non_craftable
                and c.rarity in CRAFT_RARITIES]
    return min(rarities) if rarities else None


@dataclass(slots=True)
class WishItem:
    name: str
    rarity: Rarity | None  # crafting rarity; None = not craftable
    copies: int  # copies missing: the most any one deck lacks (decks share the copies you own)
    decks: list[str] = field(default_factory=list)  # deck ids needing it
    craftable_now: bool = False
    craft_only: bool = False  # in no pack on sale: crafting is the only way to get it

    @property
    def deck_count(self) -> int:
        return len(self.decks)


def default_deck_filter(deck: Deck) -> bool:
    return "Brawl" in (deck.format or "") and not deck.is_precon


def unfinished(decks: Iterable[Deck], owned: Counter[str], card_db: CardDB) -> list[DeckNeeds]:
    """Needs of every deck with known contents and at least one missing card."""
    out = []
    for d in decks:
        if d.zones is None:
            continue
        n = deck_needs(d, owned, card_db)
        if n.missing:
            out.append(n)
    return out


def wishlist(needs: list[DeckNeeds], card_db: CardDB, non_craftable: set[int],
             wildcards: dict[str, int], focus: set[str] | None = None,
             in_packs: set[str] | None = None, craft_only: bool = False) -> list[WishItem]:
    """`in_packs`: names some pack on sale can give; a craftable card outside it is craft-only
    and comes first among cards needed by as many decks. `craft_only`: list only those."""
    items: dict[str, WishItem] = {}
    for n in needs:
        for name, copies in n.missing.items():
            item = items.get(name)
            if item is None:
                item = items[name] = WishItem(name, craft_rarity(name, card_db, non_craftable), 0)
            item.copies = max(item.copies, copies)
            item.decks.append(n.deck.deck_id)
    if in_packs is not None:
        for i in items.values():
            i.craft_only = i.rarity is not None and i.name not in in_packs

    def order(i: WishItem):
        # Craft-only first among cards needed by as many decks (user's choice); mythic before
        # rare when otherwise equal (user's choice); not craftable last.
        return (-i.deck_count, not i.craft_only, -i.copies, -(i.rarity if i.rarity is not None else -1), i.name)

    ranked = sorted(items.values(), key=order)
    if focus is not None:  # it picks the cards; their order stays that of every deck (user's choice)
        ranked = [i for i in ranked if focus.intersection(i.decks)]
    if craft_only:
        ranked = [i for i in ranked if i.craft_only]

    # Craftable now: greedy down the shown list, per rarity.
    left = {r: wildcards.get(RARITY_KEY[r], 0) for r in CRAFT_RARITIES}
    for i in ranked:
        if i.rarity is not None and left[i.rarity] >= i.copies:
            left[i.rarity] -= i.copies
            i.craftable_now = True
    return ranked


def wildcard_totals(items: list[WishItem], wildcards: dict[str, int]) -> dict[str, dict[str, int]]:
    """Per rarity: wildcards owned and copies needed for the listed items."""
    needed = Counter()
    for i in items:
        if i.rarity is not None:
            needed[RARITY_KEY[i.rarity]] += i.copies
    return {k: {"have": wildcards.get(k, 0), "need": needed[k]} for k in RARITY_KEY.values()}
