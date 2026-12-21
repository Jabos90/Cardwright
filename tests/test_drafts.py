"""Draft events in History (core/drafts.py), with made-up runs and cards."""

from types import SimpleNamespace

from cardwright.core import drafts, events


class Labels:
    def set_name(self, code):
        return {"DAR": "Dominaria"}.get(code, code)

    def event(self, name):
        return name


DB = SimpleNamespace(by_id={}, canonical_name=lambda g: f"card {g}")


def card(g, delta, owned, new=True):
    return {"grp_id": g, "name": f"card {g}", "set": "DAR", "rarity": "common", "delta": delta, "owned": owned, "new": new}


RUN = {"key": "c1", "event": "PremierDraft_DAR_20261215", "joined_at": "2026-12-21T16:24:41+00:00",
       "fee": {"tokens": {"DraftToken": -1}}, "completed_at": "2026-12-21T16:43:44+00:00", "wins": 0, "losses": 0,
       "pool": [5, 7, 5], "picks": [{"pack": 1, "pick": 1, "grp_id": 5}, {"pack": 1, "pick": 2, "grp_id": 7},
                                    {"pack": 2, "pick": 1, "grp_id": 5}]}


def entry(cards, at="2026-12-21T16:49:11+00:00", since="2026-12-21T16:16:02+00:00", **kw):
    return {"id": 108, "at": at, "since": since, "trigger": "DeckBuilder", "title": "Received 3 cards", "cards": cards, **kw}


def test_picks_in_order_one_line_each_numbered():
    e = entry([card(5, 2, 2), card(7, 1, 3, new=False)])
    used, placed = {}, {}
    assert drafts.annotate(e, [RUN], used, placed, DB, Labels()) is None  # this entry becomes the draft's
    assert e["title"] == "Premier Draft: Dominaria" and e["cards"] == []
    packs = e["draft"]["packs"]
    assert [p["name"] for p in packs] == ["Pack 1", "Pack 2"]
    assert [(c["grp_id"], c["owned"], c["new"]) for p in packs for c in p["cards"]] == [(5, 1, True), (7, 3, False), (5, 2, False)]
    assert e["draft"]["tokens"] == {"Draft Token": -1} and placed["c1"] is e


def test_not_before_the_draft_is_complete():
    e = entry([card(5, 2, 2), card(7, 1, 3)], at="2026-12-21T16:30:00+00:00")
    drafts.annotate(e, [RUN], {}, {}, DB, Labels())
    assert "draft" not in e


def test_a_gem_fee_moves_to_the_draft():
    """Paid with gems and scanned before the draft ended: the gems belong to the draft's entry."""
    run = {**RUN, "fee": {"gems": -1500}}
    paid = entry([], at="2026-12-21T16:30:00+00:00", gems=-1500, title="Currency changed")
    e = entry([card(5, 2, 2), card(7, 1, 3)], since=paid["at"])
    used = {}
    drafts.annotate(e, [run], used, {}, DB, Labels())
    drafts.move_fees([paid, e], [run], used)
    assert paid["gems"] == 0 and e["gems"] == -1500


def test_a_prize_joins_the_draft():
    e = entry([card(5, 2, 2), card(7, 1, 3)])
    placed = {}
    drafts.annotate(e, [RUN], {}, placed, DB, Labels())
    later = entry([card(9, 1, 1)], at="2026-12-21T18:00:00+00:00", trigger="EventClaimPrize", title="Received 1 card")
    claim = {"key": "c1@x", "event": RUN["event"], "course": "c1", "at": later["at"], "cards": [9], "gold": 0, "gems": 0,
             "boosters": [], "cosmetics": [], "wins": 3, "losses": 3}
    events.annotate(later, [claim], placed, DB, Labels())
    assert [c["grp_id"] for c in e["event"]["prizes"]] == [9] and (e["event"]["wins"], e["event"]["losses"]) == (3, 3)


def test_names():
    assert drafts.kind("QuickDraft_DSK_20250101") == "Quick Draft" and drafts.kind("TradSealed_X_1") == "Traditional Sealed"


def test_a_prize_of_gems_and_a_pack_joins_the_draft_not_an_older_scan():
    """2026-12-21: a 0-3 Premier Draft paid 50 gems and a pack. An older prize scan (another
    event) must not take it; the pack and the gems go to the draft's entry."""
    e = entry([card(5, 2, 2), card(7, 1, 3)])
    placed = {}
    drafts.annotate(e, [RUN], {}, placed, DB, Labels())
    claim = {"key": "c1@y", "event": RUN["event"], "course": "c1", "at": "2026-12-21T18:08:54+00:00", "cards": [],
             "gold": 0, "gems": 50, "boosters": [{"set": "DAR", "count": 1}], "cosmetics": [], "wins": 0, "losses": 3}
    older = entry([], at="2026-12-16T21:39:18+00:00", trigger="EventClaimPrize", title="Currency changed")
    assert events.annotate(older, [claim], placed, DB, Labels()) == [] and "c1@y" not in placed
    scan = entry([], at="2026-12-21T18:08:59+00:00", trigger="EventClaimPrize", title="Gained 1 pack", gems=50,
                 packs=[{"collation_id": 100007, "set": "DAR", "delta": 1}])
    events.annotate(scan, [claim], placed, DB, Labels())
    assert e["gems"] == 50 and e["packs"] == [{"collation_id": 100007, "set": "DAR", "delta": 1}]
    assert scan["gems"] == 0 and scan["packs"] == [] and (e["event"]["wins"], e["event"]["losses"]) == (0, 3)
