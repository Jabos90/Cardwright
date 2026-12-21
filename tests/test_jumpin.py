"""Jump In! runs in History, with the run from the 2026-12-16 session (card ids only)."""

from collections import Counter

from cardwright.core import jumpin
from cardwright.core.history import RARITY_NAMES
from cardwright.loc import Labels

POOL = [92215, 92252, 92217, 92216, 92250, 92234, 92223, 92224, 92240, 92222, 92343, 92205, 96612, 96812, 96744,
        96591, 96799, 96617, 96740, 96584, 96730, 96717, 96723, 95073, 95799, 95799] + [98594] * 8 + [98591] * 6
RUN = {"key": "run-1", "event": "Jump_In_2024", "offers": [], "pool": POOL, "prize": [98386], "wins": 1, "losses": 1,
       "ended": True, "chosen": [{"packet": "SJMP_PacketName_DSK_Delirium", "colors": "R", "cover": 92240},
                                 {"packet": "SJMP_PacketName_EOE_Stations", "colors": "WR", "cover": 96799}]}
LABELS = Labels(packets={"SJMP_PacketName_DSK_Delirium": "Delirium", "SJMP_PacketName_EOE_Stations": "Stations"},
                events={"Jump_In": "Jump In!", "MWM_Momir": "Midweek Magic: Momir"})


def entry_for(card_db, skip=()):
    """The collection change the run makes: every non-basic card once, except `skip` (owned 4)."""
    cards = []
    for g, n in Counter(POOL + [98386]).items():
        c = card_db.by_id[g]
        if int(c.rarity) == 1 or g in skip:
            continue
        cards.append({"grp_id": g, "name": card_db.canonical_name(g), "set": c.set_code, "delta": n,
                      "rarity": RARITY_NAMES[int(c.rarity)], "owned": 2, "new": False})
    cards.append({"grp_id": 1, "name": "Something else", "set": "XYZ", "delta": 1, "rarity": "rare", "owned": 1, "new": True})
    return {"title": "Collection changed", "cards": cards}


def test_run_becomes_packets(card_db):
    e = entry_for(card_db)
    jumpin.annotate(e, [RUN], {}, card_db, LABELS)
    j = e["jump_in"]
    assert e["title"] == "Played 'Jump In!'"
    assert [p["name"] for p in j["packets"]] == ["Delirium", "Stations"]
    assert [p["set"] for p in j["packets"]] == ["DSK", "EOE"]
    assert all(card_db.by_id[c["grp_id"]].set_code == "DSK" for c in j["packets"][0]["cards"])
    assert len(j["packets"][0]["cards"]) == 12 and len(j["packets"][1]["cards"]) == 12  # 11 cards and the dual land
    assert j["lands"] == []  # basics are left out; the dual land sits in its packet
    crag = [c for c in j["packets"][1]["cards"] if c["name"] == "Wind-Scarred Crag"]
    assert j["packets"][1]["name"] == "Stations" and crag[0]["delta"] == 3 and crag[0]["converted"] == 0
    assert [c["name"] for c in j["prize"]] == ["Shinestriker"]
    assert [c["name"] for c in e["cards"]] == ["Something else"]  # the rest stays outside
    assert j["packets"][1]["cards"][0]["rarity"] == "mythic"  # Dawnsire first


def test_copies_past_four_are_marked(card_db):
    dawnsire = next(g for g in POOL if card_db.canonical_name(g).startswith("Dawnsire"))
    e = entry_for(card_db, skip={dawnsire})
    jumpin.annotate(e, [RUN], {}, card_db, LABELS)
    c = next(c for c in e["jump_in"]["packets"][1]["cards"] if c["grp_id"] == dawnsire)
    assert c["converted"] == 1 and c["into"] == "gems"


def test_a_run_is_used_once(card_db):
    used = {}
    first, second = entry_for(card_db), entry_for(card_db)
    jumpin.annotate(first, [RUN], used, card_db, LABELS)
    jumpin.annotate(second, [RUN], used, card_db, LABELS)
    assert "jump_in" in first and "jump_in" not in second


def test_prize_claimed_later_is_its_own_entry(card_db):
    used = {}
    picks = entry_for(card_db)
    picks["cards"] = [c for c in picks["cards"] if c["grp_id"] != 98386]
    jumpin.annotate(picks, [RUN], used, card_db, LABELS)
    assert picks["jump_in"]["prize"] == []
    claim = {"title": "Collection changed", "gold": 250, "cards": [{"grp_id": 98386, "name": "Shinestriker", "set": "ECL",
                                                                   "delta": 1, "rarity": "uncommon", "owned": 1, "new": True}]}
    jumpin.annotate(claim, [RUN], used, card_db, LABELS)
    assert [c["name"] for c in picks["jump_in"]["prize"]] == ["Shinestriker"]  # moved into the run's entry
    assert claim["cards"] == [] and claim["title"] == "Currency changed" and not claim.get("drop")
    nothing_else = {"title": "Collection changed", "cards": [{"grp_id": 98386, "name": "Shinestriker", "set": "ECL",
                                                              "delta": 1, "rarity": "uncommon", "owned": 1, "new": True}]}
    used2 = {}
    picks2 = entry_for(card_db)
    picks2["cards"] = [c for c in picks2["cards"] if c["grp_id"] != 98386]
    jumpin.annotate(picks2, [RUN], used2, card_db, LABELS)
    jumpin.annotate(nothing_else, [RUN], used2, card_db, LABELS)
    assert nothing_else["drop"]


def test_packet_set_codes():
    assert jumpin.packet_set("SJMP_PacketName_DSK_Delirium") == "DSK"
    assert jumpin.packet_set("ECL_Burdened") == "ECL"



def test_event_prizes_join_one_entry(card_db):
    """2026-12-16, Midweek Magic: Momir: the first prize makes the event's entry; a later prize
    of the same event joins it, and what is left of that change (gold only) is dropped."""
    from cardwright.core import events
    card = {"grp_id": 100493, "name": "Donatello, Mutant Mechanic", "set": "TMT", "delta": 1, "rarity": "mythic", "owned": 1, "new": True}
    first = {"trigger": "EventClaimPrize", "title": "Collection changed", "cards": [dict(card)], "gold": 0, "gems": 0}
    claims = [{"key": "c@1", "event": "MWM_Momir_20261215", "course": "c", "at": "1", "cards": [100493], "gold": 0, "gems": 0,
               "boosters": [], "wins": 1, "losses": 1},
              {"key": "c@2", "event": "MWM_Momir_20261215", "course": "c", "at": "2", "cards": [98386], "gold": 250, "gems": 0,
               "boosters": [], "wins": 2, "losses": 1}]
    placed = {}
    events.annotate(first, claims, placed, card_db, LABELS)
    assert first["title"] == "Played 'Midweek Magic: Momir'" and first["cards"] == []
    assert [c["name"] for c in first["event"]["prizes"]] == ["Donatello, Mutant Mechanic"]
    second = {"trigger": "EventClaimPrize", "title": "Collection changed", "gold": 250, "gems": 0,
              "cards": [{"grp_id": 98386, "name": "Shinestriker", "set": "ECL", "delta": 1, "rarity": "uncommon", "owned": 1, "new": True}]}
    events.annotate(second, claims, placed, card_db, LABELS)
    assert [c["name"] for c in first["event"]["prizes"]] == ["Donatello, Mutant Mechanic", "Shinestriker"]
    assert first["gold"] == 250 and first["event"]["wins"] == 2
    assert second["cards"] == [] and second["gold"] == 0 and second["title"] == "Currency changed"
