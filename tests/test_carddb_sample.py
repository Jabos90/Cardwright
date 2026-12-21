"""Card database facts on the made-up card database (tests/data/arena.py), shaped like Arena's."""

from collections import Counter

from cardwright.carddb import Rarity


def test_version_and_size(card_db):
    import arena
    assert card_db.data_version == arena.DATA_VERSION
    assert len(card_db) == len(arena.all_cards()) + len(arena.UNTITLED)
    assert len(card_db.alt_to_base) == 2  # distinct alt printings
    assert sum(map(len, card_db.alt_to_base.values())) == 3  # table rows


def test_names_are_plain(card_db):
    named = [c for c in card_db.by_id.values() if c.name is not None]
    assert not [c for c in named if "<" in c.name]
    assert len(card_db.by_id) - len(named) == 4  # rows with no title at all


def test_rebalanced_cards_have_a_prefix(card_db):
    reb = [c for c in card_db.by_id.values() if c.is_rebalanced]
    assert reb and all(c.name.startswith("A-") for c in reb)


def test_primary_cards_have_known_rarity(card_db):
    prim = [c for c in card_db.by_id.values() if c.is_primary and not c.is_token]
    assert all(c.rarity != Rarity.UNKNOWN for c in prim)


def test_rarity_differs_between_printings(card_db):
    rip = {c.set_code: c.rarity for c in card_db.by_name["Rest in Peace"] if c.is_primary}
    for s in ("AKR", "OMB", "WOT"):
        assert rip[s] == Rarity.RARE
    for s in ("BIG", "MAR"):
        assert rip[s] == Rarity.MYTHIC


def test_foundations_booster_pool(card_db):
    pool = Counter(c.rarity for c in card_db.by_id.values()
                   if c.set_code == "FDN" and c.draft_content and c.is_primary and not c.is_token)
    assert pool == {Rarity.COMMON: 51, Rarity.UNCOMMON: 12, Rarity.RARE: 8,
                    Rarity.MYTHIC: 4, Rarity.BASIC_LAND: 1}  # the set's own and Llanowar Elves; no token


def test_rebalanced_printings_count_as_the_original(card_db):
    """Arena's Alchemy deck builder (2026-12-17) showed the originals' copies: Geological
    Appraiser 2 (with 2 originals and 1 A- printing listed in the collection)."""
    from cardwright.core.needs import owned_by_name
    by_name = {}
    for c in card_db.by_id.values():
        if c.name:
            by_name.setdefault(c.name, []).append(c)
    orig = next(c for c in by_name["Geological Appraiser"] if c.is_primary)
    reb = next(c for c in by_name["A-Geological Appraiser"])
    assert card_db.canonical_name(reb.grp_id) == "Geological Appraiser"
    owned = owned_by_name({orig.grp_id: 2, reb.grp_id: 1}, card_db)
    assert owned["Geological Appraiser"] == 2 and "A-Geological Appraiser" not in owned
