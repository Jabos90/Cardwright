"""Ranking the Jump In! packets on offer (core/offer.py)."""

from cardwright.core.offer import chances, rank


def card(grp, rarity, owned, pct=100, slot=None):
    return {"grp_id": grp, "rarity": rarity, "owned": owned, "pct": pct, "slot": slot}


def test_a_slot_counts_once_and_fixed_cards_are_certain():
    cards = [card(1, "mythic", 0, 20, slot=0), card(2, "rare", 0, 80, slot=0), card(3, "common", 0)]
    c = chances(cards, 1)
    assert round(c["mythic"]["p"], 3) == 0.2 and round(c["rare"]["p"], 3) == 0.8 and c["common"]["p"] == 1.0
    assert c["uncommon"]["p"] == 0.0


def test_two_slots_combine():
    cards = [card(1, "uncommon", 0, 50, slot=0), card(2, "uncommon", 0, 50, slot=1)]
    assert round(chances(cards, 1)["uncommon"]["p"], 3) == 0.75


def test_mythic_chance_decides_before_rare():
    a = {"key": "A", "cards": [card(1, "mythic", 0, 20, slot=0), card(2, "rare", 4, 80, slot=0)]}
    b = {"key": "B", "cards": [card(3, "rare", 0)]}
    medals = {r["key"]: r["medal"] for r in rank([a, b], 4)}
    assert medals == {"A": "gold", "B": None}


def test_ties_at_the_top_are_silver_and_all_equal_is_none():
    a = {"key": "A", "cards": [card(1, "rare", 0)]}
    b = {"key": "B", "cards": [card(2, "rare", 0)]}
    c = {"key": "C", "cards": [card(3, "common", 0)]}
    assert {r["key"]: r["medal"] for r in rank([a, b, c], 4)} == {"A": "silver", "B": "silver", "C": None}
    assert {r["key"]: r["medal"] for r in rank([a, b], 4)} == {"A": None, "B": None}


def test_the_next_tier_breaks_a_tie():
    a = {"key": "A", "cards": [card(1, "rare", 1)]}  # 1 -> 2 copies
    b = {"key": "B", "cards": [card(2, "rare", 3)]}  # 3 -> 4 copies
    assert {r["key"]: r["medal"] for r in rank([a, b], 4)} == {"A": "gold", "B": None}
    assert {r["key"]: r["medal"] for r in rank([a, b], 1)} == {"A": None, "B": None}  # tiers past 1 not asked for
