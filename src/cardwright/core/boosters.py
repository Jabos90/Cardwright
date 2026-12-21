"""Booster Helper: which packs are most likely to contain cards the unfinished decks need.

See docs/plan-booster-helper.md for the rules and why they were chosen.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from ..carddb import CardDB, Rarity
from .needs import DeckNeeds

PACK_RARITIES = (Rarity.COMMON, Rarity.UNCOMMON, Rarity.RARE, Rarity.MYTHIC)

# Expected cards of each rarity in one Arena pack (Wizards' drop-rate page): 5 commons, 2 uncommons,
# 1 rare slot that is a mythic in 1 of N packs. N is each set's own (sources/drop_rates), else
# FALLBACK_MYTHIC (1 in 7, Wizards' rate for most sets since 2020).
FALLBACK_MYTHIC = 7.0
MYTHIC_RATE = 1 / FALLBACK_MYTHIC
SLOTS = {Rarity.COMMON: 5.0, Rarity.UNCOMMON: 2.0, Rarity.RARE: 1 - MYTHIC_RATE, Rarity.MYTHIC: MYTHIC_RATE}


def slots(code: str, rates: dict[str, float] | None = None) -> dict[Rarity, float]:
    """Expected cards of each rarity in one pack of this set."""
    m = 1 / ((rates or {}).get(code) or FALLBACK_MYTHIC)
    return {Rarity.COMMON: 5.0, Rarity.UNCOMMON: 2.0, Rarity.RARE: 1 - m, Rarity.MYTHIC: m}
# A Mythic Booster (Wizards' drop-rate page): its rare slot is always a mythic (or a rare wildcard,
# which a normal pack's rare slot can be too); the rest as in a normal pack. 260 gems or 1300 gold,
# where a normal pack is 200 gems or 1000 gold: it pays off when it scores over 1.3 times as much.
MYTHIC_SLOTS = {Rarity.COMMON: 5.0, Rarity.UNCOMMON: 2.0, Rarity.RARE: 0.0, Rarity.MYTHIC: 1.0}
PACK_PRICE = {"gems": 200, "gold": 1000}
MYTHIC_PACK_PRICE = {"gems": 260, "gold": 1300}
# Sets on sale without a Mythic Booster in Arena's store (seen by the user, 2026-12-20): the sets
# Arena opened with, Ixalan to Core Set 2020; the two Arena remasters of 2020; and the mini-set
# March of the Machine: The Aftermath. Every other set is taken to have one (Khans of Tarkir and
# Shadows over Innistrad Remastered, older sets added to Arena later, do); a set can be marked
# otherwise on the Boosters tab.
NO_MYTHIC_PACK = {"XLN", "RIX", "DAR", "M19", "GRN", "RNA", "WAR", "M20", "AKR", "KLR", "MAT"}
DEFAULT_WEIGHTS = {Rarity.COMMON: 1.0, Rarity.UNCOMMON: 3.0, Rarity.RARE: 10.0, Rarity.MYTHIC: 20.0}
DEFAULT_EXCLUSIVE = 2.0  # a needed card only one set on sale has counts this many times
# New cards: a pack of nothing but cards you own no copy of scores this much more (0.2 = +20%),
# a pack with nothing new gets no bonus. Proportional, so it moves near neighbours but never lets
# a set jump past one that gives more of what the decks need.
DEFAULT_NEW_BONUS = 0.2
PACK_SIZE = sum(SLOTS.values())
# How much the odds count: a needed card is worth weight * chance^ODDS. 1 is plain expected value;
# below 1, long shots lose less; above 1, sure things win more. Set by calibration.
DEFAULT_ODDS = 1.0
# A card several decks need: each deck past the first adds this much (0.5 = +50%).
DEFAULT_DECKS = 0.5


def card_value(weight: float, chance: float, exclusive: bool, decks: int, exclusive_factor: float,
               odds: float, decks_bonus: float) -> float:
    """What one needed card adds to a pack's score."""
    return (weight * chance ** odds * (exclusive_factor if exclusive else 1.0)
            * (1 + decks_bonus * max(0, decks - 1)))


def copy_value(owned: int) -> float:
    """How new a card you own `owned` copies of is: 1 for none, falling steeply (the first copy is what
    a Brawl deck needs) to 0 at 4, where a copy only turns into vault progress: 1, 0.56, 0.25, 0.06, 0."""
    return max(0.0, 1 - owned / 4) ** 2

# Bonus sheets with their own set code and no DigitalReleaseSet: the set whose packs carry them.
BONUS_SHEETS = {
    "STA": "STX",  # Strixhaven Mystical Archive
    "BRR": "BRO",  # Retro Artifacts
    "MUL": "MOM",  # Multiverse Legends
    "SIS": "SIR",  # Shadows of the Past
    "WOT": "WOE",  # Enchanting Tales
    "BIG": "OTJ",  # The Big Score
    "OTP": "OTJ",  # Breaking News
    "FCA": "FIN",  # Through the Ages
    "EOS": "EOE",  # Stellar Sights
    "TLE": "TLA",  # Avatar Extra
    "SOA": "SOS",  # Secrets of Strixhaven Mystical Archive
    "PZA": "TMT",  # Partner Source Overlays
    "SDS": "TRK",  # Stardates Cards
}
# DigitalReleaseSet values that put a card into another set's packs, e.g. "SPG-MKM".
_SHEET_IN_SET = re.compile(r"^(?:SPG|LIST|MAR|OMB)-([A-Z0-9]+)$")
# Through the Omenpaths (OM1) was the stand-in for Marvel's Spider-Man before Arena had the rights;
# it was replaced by SPM, so its bonus sheet (OMB-OM1) counts toward Spider-Man packs.
RENAMED_SETS = {"OM1": "SPM"}
EXCLUDED = {"ANB"}  # Arena Base Set: not sold
MIN_COMMONS = 50


@dataclass
class Pool:
    code: str
    first_grp_id: int  # lowest GrpId among the set's own cards: order of addition to the client
    cards: dict[str, Rarity] = field(default_factory=dict)  # name -> rarity in this pool

    def size(self, rarity: Rarity) -> int:
        return sum(1 for r in self.cards.values() if r == rarity)


def pack_set(card) -> str | None:
    """The set whose packs can contain this printing, or None."""
    if not card.draft_content or not card.is_primary or card.is_token or card.rarity not in PACK_RARITIES:
        return None
    if card.release_set:
        m = _SHEET_IN_SET.match(card.release_set)
        return RENAMED_SETS.get(m.group(1), m.group(1)) if m else None
    return BONUS_SHEETS.get(card.set_code, card.set_code)


def build_pools(card_db: CardDB) -> dict[str, Pool]:
    """Booster pools of the sets that are sold as packs (see the plan, rule 2)."""
    pools: dict[str, Pool] = {}
    for card in card_db.by_id.values():
        code = pack_set(card)
        if code is None:
            continue
        pool = pools.setdefault(code, Pool(code, card.grp_id))
        if card.set_code == code:
            pool.first_grp_id = min(pool.first_grp_id, card.grp_id)
        old = pool.cards.get(card.name)
        if old is None or card.rarity < old:  # a name in two rarities: count the likelier one
            pool.cards[card.name] = card.rarity
    return {c: p for c, p in pools.items()
            if c not in EXCLUDED and not c.startswith("Y") and p.size(Rarity.COMMON) >= MIN_COMMONS}


def default_enabled(pools: dict[str, Pool]) -> set[str]:
    """Every pool: the user found even the oldest sets (Ixalan, Dominaria, ...) in the store.

    No list of store products exists in the client data; the user marks exceptions by hand.
    """
    return set(pools)


@dataclass
class SetScore:
    code: str
    need: dict[Rarity, list[str]]  # needed names in this pool, by rarity
    pool_size: dict[Rarity, int]  # after duplicate protection for rare and mythic
    per_pack: float  # expected needed cards in one pack
    score: float  # weighted, or plain count
    others: int  # needed cards for decks outside the focus (tie-break)
    exclusive: int = 0  # enabled set: needed cards no other enabled set has; disabled: cards it would add
    new_per_pack: float = 0.0  # the new-cards bonus's measure: copy_value per card, per pack
    unowned_per_pack: float = 0.0  # expected cards you own none of, in one pack (the New column)
    mythic_score: float = 0.0  # the same, for a Mythic Booster of this set (weighted)
    mythic_per_pack: float = 0.0

    @property
    def needed(self) -> int:
        return sum(len(v) for v in self.need.values())


def rank(pools: dict[str, Pool], needs: list[DeckNeeds], owned: Counter[str], enabled: set[str],
         focus_deck: str | None = None, weights: dict[Rarity, float] | None = None,
         plain: bool = False, exclusive_factor: float = DEFAULT_EXCLUSIVE,
         new_bonus: float = DEFAULT_NEW_BONUS, odds: float = DEFAULT_ODDS, decks_bonus: float = DEFAULT_DECKS,
         rates: dict[str, float] | None = None) -> tuple[list[SetScore], list[str]]:
    """Score every pool; returns (scores best first, needed names in no enabled pool).

    Weighted score: the sum of card_value over the needed cards (chance = slots_r / pool_r, with the
    set's own mythic rate), times 1 + new_bonus * (the share of a pack that is new to you). Per pack
    is the plain expected number of needed cards; plain count is the number of needed cards.
    """
    weights = weights or DEFAULT_WEIGHTS
    wanted: set[str] = set()  # names the ranking is for
    other: set[str] = set()  # names other decks need (only differs with a focus)
    decks: Counter[str] = Counter()  # how many of the ranked decks need each card
    for n in needs:
        mine = focus_deck is None or n.deck.deck_id == focus_deck
        (wanted if mine else other).update(n.missing)
        if mine:
            decks.update(set(n.missing))

    needs_in = {code: {r: sorted(nm for nm, rr in pool.cards.items() if rr == r and nm in wanted)
                       for r in PACK_RARITIES} for code, pool in pools.items()}
    where: dict[str, list[str]] = {}
    for code in enabled & pools.keys():
        for names in needs_in[code].values():
            for nm in names:
                where.setdefault(nm, []).append(code)

    scores = []
    for code, pool in pools.items():
        need = needs_in[code]
        alone = [code] if code in enabled else None  # disabled: what turning it on adds
        excl = {r: sum(1 for nm in need[r] if where.get(nm) == alone) for r in PACK_RARITIES}
        size, names_of = {}, {}
        for r in PACK_RARITIES:
            names = [nm for nm, rr in pool.cards.items() if rr == r]
            if r in (Rarity.RARE, Rarity.MYTHIC):  # duplicate protection
                names = [nm for nm in names if owned.get(nm, 0) < 4]
            size[r], names_of[r] = len(names), names

        def value(sl: dict[Rarity, float]) -> tuple[float, float, float, float]:
            """(weighted score, expected needed per pack, new per pack, unowned per pack) for these slots."""
            new_per_pack = unowned_per_pack = 0.0
            for r in PACK_RARITIES:
                names = names_of[r]
                if names and sl[r]:
                    new_per_pack += sl[r] * sum(copy_value(owned.get(nm, 0)) for nm in names) / len(names)
                    unowned_per_pack += sl[r] * sum(1 for nm in names if not owned.get(nm, 0)) / len(names)
            per_pack = sum((sl[r] * len(need[r]) / size[r]) if size[r] else 0.0 for r in PACK_RARITIES)
            score = sum(card_value(weights[r], sl[r] / size[r], where.get(nm) == alone, decks[nm] or 1,
                                   exclusive_factor, odds, decks_bonus)
                        for r in PACK_RARITIES if size[r] and sl[r] for nm in need[r])
            return score * (1 + new_bonus * new_per_pack / PACK_SIZE), per_pack, new_per_pack, unowned_per_pack

        score, per_pack, new_per_pack, unowned_per_pack = value(slots(code, rates))
        if plain:
            score = float(sum(len(v) for v in need.values()))
        m_score, m_per_pack, _, _ = value(MYTHIC_SLOTS) if size[Rarity.MYTHIC] else (0.0, 0.0, 0.0, 0.0)
        others = sum(1 for nm in pool.cards if nm in other and nm not in wanted)
        scores.append(SetScore(code, need, size, per_pack, score, others, sum(excl.values()), new_per_pack, unowned_per_pack,
                               m_score, m_per_pack))

    unreachable = sorted(wanted - where.keys())
    scores.sort(key=lambda s: (-s.score, -s.per_pack, -s.others, s.code))
    return scores, unreachable
