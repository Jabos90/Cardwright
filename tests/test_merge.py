from datetime import datetime

from cardwright.core.merge import merge


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute).astimezone().isoformat()  # this PC's time, as the days are


def title(verb, n, what):
    return f"{verb} {n} {what}{'s' if n != 1 else ''}"


def crafted(when, *names):
    return {"id": when, "at": when, "title": title("Crafted", len(names), "card"), "wildcards": {"rare": -len(names)},
            "cards": [{"name": n, "delta": 1} for n in names]}


def got(when, verb="Bought", gold=0, **sets):
    return {"at": when, "title": title(verb, sum(sets.values()), "pack"), "gold": gold,
            "packs": [{"set": s, "delta": d} for s, d in sets.items()]}


def opened(when, *sets):
    return {"at": when, "title": title("Opened", len(sets), "pack"), "opened": [{"set": s, "cards": []} for s in sets]}


def titles(*entries):
    return [e["title"] for e in merge(list(entries))]


def times(e):
    return [m["title"] for m in e.get("merged") or []]


def test_close_together_is_one_plain_entry_also_across_midnight():
    (e,) = merge([crafted(at(20, 23, 59), "A", "B"), crafted(at(21, 0, 1), "C")])
    assert e["title"] == "Crafted 3 cards" and e["at"] == at(21, 0, 1) and not e["merged"]
    assert e["wildcards"] == {"rare": -3} and [c["src"]["id"] for c in e["cards"]] == [at(20, 23, 59)] * 2 + [at(21, 0, 1)]


def test_further_apart_keeps_the_times_and_ends_with_the_day():
    (e,) = merge([crafted(at(20, 12), "A", "B", "C"), crafted(at(20, 12, 5), "D"), crafted(at(20, 16), "E", "F")])
    assert e["title"] == "Crafted 6 cards"
    assert e["merged"] == [{"at": at(20, 12, 5), "title": "Crafted 4 cards"}, {"at": at(20, 16), "title": "Crafted 2 cards"}]
    assert titles(crafted(at(20, 22), "A"), crafted(at(21, 9), "B")) == ["Crafted 1 card"] * 2


def test_only_the_same_kind_and_never_things_with_a_name():
    style = {"at": at(20, 12), "title": "Received 1 style", "cosmetics": [{"cosmetic": "Style"}]}
    card = {"at": at(20, 12), "title": "Received 1 card", "duplicates": {"uncommon": 1}, "vault": 0.3}
    (e,) = merge([card, card])
    assert e["title"] == "Received 2 cards" and e["duplicates"] == {"uncommon": 2} and e["vault"] == 0.6
    assert titles(style, style) == ["Received 2 styles"]
    for a, b in ((card, style), (got(at(20, 12), AAA=1), got(at(20, 12), "Gained", AAA=1))):
        assert titles(a, b) == [a["title"], b["title"]]
    for name in ("Achievement: Rare Drafter", "Played 'Jump In!'", "Received 'Dragons' Precon", "Collection changed", "Daily win 5"):
        assert titles({"at": at(20, 12), "title": name}, {"at": at(20, 12), "title": name}) == [name] * 2


def test_packs_opened_right_away_are_one_entry():
    (e,) = merge([got(at(20, 12), gold=-2000, AAA=1, BBB=1), opened(at(21, 9), "BBB", "AAA")])  # no time limit
    assert (e["title"], e["gold"], len(e["packs"]), len(e["opened"])) == ("Opened 2 packs", -2000, 2, 2)
    assert times(e) == ["Bought 2 packs", "Opened 2 packs"]
    noon = at(20, 12)
    for es in ([got(noon, AAA=1), opened(noon, "BBB")],  # another pack
               [got(noon, AAA=1), opened(noon, "AAA", "AAA")],  # more than were got
               [got(noon, AAA=2), opened(noon, "AAA")],  # fewer
               [got(noon, AAA=1), {"at": noon, "title": "Daily win 1"}, opened(noon, "AAA")],  # something in between
               [{**got(noon), "title": "Gained 1 pack", "packs": [{"set": None, "delta": 1}]}, opened(noon, None)],  # unknown set
               [{**got(noon, AAA=1), "title": "Bought 4 items", "cosmetics": [{}]}, opened(noon, "AAA")]):
        assert titles(*es) == [e["title"] for e in es]


def test_merged_entries_merge_again():
    two = [got(at(20, 12), gold=-2000, AAA=2), opened(at(20, 12, 1), "AAA", "AAA"),
           got(at(20, 12, 5), gold=-1000, AAA=1), opened(at(20, 12, 6), "AAA")]
    (e,) = merge(two)
    assert (e["title"], e["gold"], e["packs"][0]["delta"]) == ("Opened 3 packs", -3000, 3)
    assert times(e) == ["Bought 2 packs", "Opened 2 packs", "Bought 1 pack", "Opened 1 pack"]
    # bought three, opened in two goes: only together are they the ones bought
    assert titles(got(at(20, 12), AAA=2, BBB=1), opened(at(20, 12, 1), "BBB"), opened(at(20, 12, 20), "AAA", "AAA")) == ["Opened 3 packs"]
    # another purchase opened in between
    assert titles(got(at(20, 12), AAA=2), opened(at(20, 12), "AAA"), got(at(20, 12), BBB=1), opened(at(20, 12), "BBB"),
                  opened(at(20, 12), "AAA")) == ["Opened 3 packs"]
