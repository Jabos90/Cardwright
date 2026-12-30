"""Booster Helper rules (docs/plan-booster-helper.md)."""

from collections import Counter

import pytest

from cardwright.carddb import Rarity
from cardwright.core.boosters import SLOTS, build_pools, default_enabled, pack_set, rank
from cardwright.core.needs import DeckNeeds
from cardwright.logparse import Deck


@pytest.fixture(scope="module")
def pools(card_db):
    return build_pools(card_db)


def first(card_db, **kw):
    return next(c for c in card_db.by_id.values() if all(getattr(c, k) == v for k, v in kw.items()))


def test_pack_set_follows_release_set_and_bonus_sheets(card_db):
    assert pack_set(first(card_db, release_set="SPG-MKM", draft_content=True)) == "MKM"
    assert pack_set(first(card_db, set_code="STA", draft_content=True, is_primary=True)) == "STX"
    assert pack_set(first(card_db, release_set="CUBE-52.60", draft_content=True)) is None
    assert pack_set(first(card_db, set_code="TRK", draft_content=False, is_primary=True)) is None


def test_pools_are_sold_sets_only(pools):
    assert {"KLR", "KHM", "TRK", "FDN", "NEO"} <= pools.keys()
    assert not {"ANB", "Y22", "Y26", "MIR", "SPG", "STA"} & pools.keys()
    on = default_enabled(pools)
    assert on == set(pools)  # every set starts on sale; the user marks exceptions
    # bonus sheets are inside their parent set's pool
    assert pools["STX"].cards["Demonic Tutor"] == Rarity.MYTHIC


def test_rank_math_and_duplicate_protection(pools, card_db):
    pool = pools["FDN"]
    rare = sorted(n for n, r in pool.cards.items() if r == Rarity.RARE)
    deck = Deck("d", "d", "", {}, {}, 0)
    needs = [DeckNeeds(deck, {rare[0]: 1})]
    owned = Counter({rare[1]: 4})  # one playset: dropped from the rare pool
    scores, unreachable = rank(pools, needs, owned, {"FDN"})
    fdn = next(s for s in scores if s.code == "FDN")
    assert fdn.pool_size[Rarity.RARE] == pool.size(Rarity.RARE) - 1
    assert fdn.per_pack == pytest.approx(SLOTS[Rarity.RARE] / fdn.pool_size[Rarity.RARE])
    assert unreachable == []
    _, unreachable = rank(pools, needs, owned, set())
    assert unreachable == [rare[0]]


def test_focus_ranks_only_that_deck(pools):
    a, b = Deck("a", "a", "", {}, {}, 0), Deck("b", "b", "", {}, {}, 0)
    neo = next(n for n, r in pools["NEO"].cards.items() if r == Rarity.MYTHIC)
    trk = next(n for n, r in pools["TRK"].cards.items() if r == Rarity.MYTHIC and n not in pools["NEO"].cards)
    needs = [DeckNeeds(a, {neo: 1}), DeckNeeds(b, {trk: 1})]
    scores, _ = rank(pools, needs, Counter(), set(pools), focus_deck="b")
    by = {s.code: s for s in scores}
    assert by["TRK"].needed == 1 and by["NEO"].needed == 0 and by["NEO"].others == 1


def test_a_focused_card_keeps_its_worth_for_every_deck(pools):
    a, b = Deck("a", "a", "", {}, {}, 0), Deck("b", "b", "", {}, {}, 0)
    neo = next(n for n, r in pools["NEO"].cards.items() if r == Rarity.MYTHIC)
    needs = [DeckNeeds(a, {neo: 1}), DeckNeeds(b, {neo: 1})]
    score = lambda ns, **kw: next(s.score for s in rank(pools, ns, Counter(), set(pools), decks_bonus=0.5, **kw)[0] if s.code == "NEO")
    assert score(needs, focus_deck="a") == pytest.approx(score(needs))
    assert score(needs, focus_deck="a") == pytest.approx(1.5 * score(needs[:1], focus_deck="a"))


def test_omenpaths_counts_as_spider_man(card_db, pools):
    alt = next(g for g in card_db.alt_to_base if card_db.by_id[g].set_code == "OM1"
               and card_db.canonical_name(g) != card_db.name_of(g))
    assert card_db.canonical_name(alt) in pools["SPM"].cards
    omb = first(card_db, release_set="OMB-OM1", draft_content=True)
    assert pack_set(omb) == "SPM"


def test_exclusive_cards_weigh_more(pools):
    deck = Deck("d", "d", "", {}, {}, 0)
    only_neo = next(n for n, r in pools["NEO"].cards.items() if r == Rarity.RARE
                    and not any(n in p.cards for c, p in pools.items() if c != "NEO"))
    needs = [DeckNeeds(deck, {only_neo: 1})]
    plain, _ = rank(pools, needs, Counter(), set(pools), exclusive_factor=1.0)
    double, _ = rank(pools, needs, Counter(), set(pools), exclusive_factor=2.0)
    a = next(s for s in plain if s.code == "NEO")
    b = next(s for s in double if s.code == "NEO")
    assert b.exclusive == 1 and b.score == pytest.approx(2 * a.score) and b.per_pack == a.per_pack


def test_copy_value_falls_steeply_to_zero_at_four():
    from cardwright.core.boosters import copy_value
    assert [copy_value(n) for n in range(6)] == [1, 0.5625, 0.25, 0.0625, 0, 0]


def test_new_cards_bonus_is_proportional(pools):
    from cardwright.core.boosters import PACK_SIZE
    deck = Deck("d", "d", "", {}, {}, 0)
    rare = next(n for n, r in pools["NEO"].cards.items() if r == Rarity.RARE)
    needs = [DeckNeeds(deck, {rare: 1})]
    none, _ = rank(pools, needs, Counter(), set(pools), new_bonus=0.0)
    some, _ = rank(pools, needs, Counter(), set(pools), new_bonus=0.2)
    a = next(s for s in none if s.code == "NEO"); b = next(s for s in some if s.code == "NEO")
    assert a.new_per_pack == pytest.approx(PACK_SIZE)  # owning nothing: every card is new
    assert b.score == pytest.approx(a.score * 1.2) and b.per_pack == a.per_pack
    owned = Counter({n: 4 for n, r in pools["NEO"].cards.items() if r in (Rarity.COMMON, Rarity.UNCOMMON)})
    full, _ = rank(pools, needs, owned, set(pools), new_bonus=0.2)
    c = next(s for s in full if s.code == "NEO")
    assert c.new_per_pack == pytest.approx(SLOTS[Rarity.RARE] + SLOTS[Rarity.MYTHIC])  # only the rare slot is new
    assert c.unowned_per_pack == pytest.approx(SLOTS[Rarity.RARE] + SLOTS[Rarity.MYTHIC])
    zero = [s for s in some if s.score == 0]
    assert zero  # a set with nothing needed stays at 0, however new its cards


def test_new_column_counts_cards_owned_none_of(pools):
    deck = Deck("d", "d", "", {}, {}, 0)
    rare = next(n for n, r in pools["NEO"].cards.items() if r == Rarity.RARE)
    one = Counter({n: 1 for n, r in pools["NEO"].cards.items() if r in (Rarity.COMMON, Rarity.UNCOMMON)})
    got, _ = rank(pools, [DeckNeeds(deck, {rare: 1})], one, set(pools))
    s = next(s for s in got if s.code == "NEO")
    rare_slot = SLOTS[Rarity.RARE] + SLOTS[Rarity.MYTHIC]
    assert s.unowned_per_pack == pytest.approx(rare_slot)  # one copy: no longer new
    assert s.new_per_pack == pytest.approx(rare_slot + 7 * 0.5625)  # but a second copy still adds value


def test_mythic_booster_scores_its_slot_as_a_mythic(pools):
    """A Mythic Booster's rare slot is always a mythic: a needed mythic counts a whole slot's worth,
    a needed rare nothing."""
    from cardwright.core.boosters import MYTHIC_SLOTS
    pool = pools["FDN"]
    mythic = sorted(n for n, r in pool.cards.items() if r == Rarity.MYTHIC)[0]
    rare = sorted(n for n, r in pool.cards.items() if r == Rarity.RARE)[0]
    deck = Deck("d", "d", "", {}, {}, 0)
    scores, _ = rank(pools, [DeckNeeds(deck, {mythic: 1})], Counter(), {"FDN"})
    fdn = next(s for s in scores if s.code == "FDN")
    assert fdn.mythic_per_pack == pytest.approx(MYTHIC_SLOTS[Rarity.MYTHIC] / fdn.pool_size[Rarity.MYTHIC])
    assert fdn.mythic_per_pack > fdn.per_pack * 6
    scores, _ = rank(pools, [DeckNeeds(deck, {rare: 1})], Counter(), {"FDN"})
    fdn = next(s for s in scores if s.code == "FDN")
    assert fdn.mythic_per_pack == 0 and fdn.per_pack > 0
