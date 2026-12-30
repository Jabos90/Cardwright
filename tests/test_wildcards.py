"""Wildcard Helper rules (docs/plan-wildcard-helper.md)."""

from collections import Counter

from cardwright.carddb import Rarity
from cardwright.core.needs import DeckNeeds
from cardwright.core.wildcards import craft_rarity, wishlist
from cardwright.logparse import Deck


def needs(did: str, missing: dict[str, int]) -> DeckNeeds:
    return DeckNeeds(Deck(did, did, "", {"Format": "HistoricBrawl"}, {}, 0), missing)


def test_craft_rarity_is_lowest_craftable_printing(card_db):
    # Rest in Peace: rare in AKR/OMB/WOT, mythic in BIG/MAR; the client asks for a rare wildcard.
    assert craft_rarity("Rest in Peace", card_db, set()) == Rarity.RARE
    rares = {c.grp_id for c in card_db.by_name["Rest in Peace"] if c.rarity == Rarity.RARE}
    assert craft_rarity("Rest in Peace", card_db, rares) == Rarity.MYTHIC
    every = {c.grp_id for c in card_db.by_name["Rest in Peace"]}
    assert craft_rarity("Rest in Peace", card_db, every) is None


def test_order_and_craftable_now(card_db):
    ns = [needs("a", {"Rest in Peace": 1, "Llanowar Elves": 1}),
          needs("b", {"Rest in Peace": 1, "Shock": 1}),
          needs("c", {"Llanowar Elves": 1})]
    items = wishlist(ns, card_db, set(), {"common": 1, "rare": 1})
    # Two decks each missing one copy share it: 1 copy missing. The higher rarity comes first.
    assert [(i.name, i.deck_count, i.copies) for i in items][:2] == [("Rest in Peace", 2, 1), ("Llanowar Elves", 2, 1)]
    # The wildcards go down the list: the rare to Rest in Peace, the common to Llanowar Elves.
    now = {i.name: i.craftable_now for i in items}
    assert now == {"Llanowar Elves": True, "Rest in Peace": True, "Shock": False}


def test_decks_share_copies(card_db):
    ns = [needs("a", {"Shock": 4}), needs("b", {"Shock": 2}), needs("c", {"Shock": 4})]
    assert [(i.copies, i.deck_count) for i in wishlist(ns, card_db, set(), {})] == [(4, 3)]


def test_focus_keeps_global_order(card_db):
    ns = [needs("a", {"Rest in Peace": 1, "Shock": 1}), needs("b", {"Rest in Peace": 1})]
    focus = wishlist(ns, card_db, set(), {}, focus={"a"})
    assert [i.name for i in focus] == ["Rest in Peace", "Shock"]


def test_focus_on_several_decks(card_db):
    """The cards any of them misses, still in the order of every deck, the highest count once."""
    ns = [needs("a", {"Shock": 2}), needs("b", {"Shock": 3}), needs("c", {"Rest in Peace": 1}),
          needs("d", {"Rest in Peace": 1}), needs("e", {"Rest in Peace": 1, "Llanowar Elves": 1})]
    focus = wishlist(ns, card_db, set(), {}, focus={"a", "b", "c"})
    assert [(i.name, i.copies, i.deck_count) for i in focus] == [("Rest in Peace", 1, 3), ("Shock", 3, 2)]


def test_craft_only_filter(card_db):
    """Only cards in no pack, and the wildcards go to those: not to a hidden card above them."""
    ns = [needs("a", {"Rest in Peace": 1, "Shock": 1}), needs("b", {"Shock": 1}), needs("c", {"Llanowar Elves": 1})]
    packs = {"Shock", "Rest in Peace"}
    every = wishlist(ns, card_db, set(), {"common": 1}, in_packs=packs)
    assert [(i.name, i.craftable_now) for i in every][0] == ("Shock", True)
    only = wishlist(ns, card_db, set(), {"common": 1}, in_packs=packs, craft_only=True)
    assert [(i.name, i.craftable_now) for i in only] == [("Llanowar Elves", True)]


def test_brawl_wishlist(card_db, log_state):
    # The decks and scan of the made-up logs: every listed card has a crafting rarity and a positive count.
    import json
    from conftest import SAMPLES
    from cardwright.core.needs import owned_by_name
    from cardwright.core.wildcards import default_deck_filter, unfinished
    from cardwright.logparse import parse_files
    from cardwright.sources.memory import parse_output
    p = SAMPLES / "scan-test.json"
    snap = parse_output(p.read_text(encoding="utf-8"), card_db)
    st = parse_files(SAMPLES / "Player-2.log")
    ns = unfinished([d for d in st.decks.values() if default_deck_filter(d)], owned_by_name(snap.counts, card_db), card_db)
    items = wishlist(ns, card_db, st.non_craftable, snap.wildcards)
    assert len(ns) == 3 and len(items) == 12  # own Brawl decks only (precons excluded): 8 + 3 + 1 missing
    assert all(i.copies > 0 and i.deck_count > 0 for i in items)
    assert [i.deck_count for i in items] == sorted((i.deck_count for i in items), reverse=True)


def test_color_identity(card_db):
    assert {c.color_identity for c in card_db.by_name["Llanowar Elves"]} == {"G"}
    assert {c.color_identity for c in card_db.by_name["Lightning Helix"]} == {"WR"}


def test_format_labels_are_the_clients_own():
    from conftest import SAMPLES
    from cardwright.loc import load_labels
    labels = load_labels(SAMPLES)
    assert labels.format("HistoricBrawl") == "Brawl"
    assert labels.format("TraditionalExplorer") == "Traditional Pioneer"
    assert labels.format("DirectGameLimited") == "Limited"
    assert labels.format("HistoricBrawlWithAllowList_20260825") == "Brawl Builder Challenge"
    assert labels.format("NoSuchFormat") == "NoSuchFormat"


def test_needed_counts_hidden_rarities():
    from cardwright.workspace import Workspace
    ws = Workspace.load()
    assert ws.ready
    full = ws.wishlist(None, False, None, None)
    rares_only = ws.wishlist(None, False, {"rare"}, None)
    assert rares_only["wildcards"] == full["wildcards"]
    assert {i["rarity"] for i in rares_only["items"]} == {"rare"}


def test_craft_only_first_among_equal_deck_counts(card_db):
    from collections import Counter
    from cardwright.core.wildcards import wishlist
    from cardwright.core.needs import DeckNeeds

    class D:
        def __init__(self, i): self.deck_id = i
    needs = [DeckNeeds(D("a"), Counter({"Alpha": 3, "Beta": 1})), DeckNeeds(D("b"), Counter({"Gamma": 1}))]
    import cardwright.core.wildcards as w
    orig = w.craft_rarity
    w.craft_rarity = lambda name, db, nc: 4
    try:
        ranked = wishlist(needs, card_db, set(), {}, in_packs={"Alpha", "Gamma"})
    finally:
        w.craft_rarity = orig
    assert [i.name for i in ranked][:2] == ["Beta", "Alpha"] and ranked[0].craft_only
