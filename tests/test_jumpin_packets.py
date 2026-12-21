"""MTGABuddy's packet page, read strictly (sources/jumpin_packets.py)."""

from datetime import datetime, timedelta, timezone

import pytest

from cardwright.sources import jumpin_packets as jp


def card(pct, rarity, grp, name):
    return (f'<span class="card-drop-rate" title="% appearance">{pct}<small>%</small></span>'
            f'<i class="ss ss-eoe ss-{rarity} ss-1-5x"></i>'
            f'<a class="card-tooltip" href="x" data-image="https://cdn/index.php?s=eoe&amp;cn=1&amp;id={grp}">{name}</a>')


def packet(name, count, cards, slots):
    rows = "".join("<tr>" + "".join(card(*c) for c in s) + "</tr>" for s in slots)
    return (f'<div class="row pack pack-1 g-0" id="pack-1" data-colors="W,R" data-set-code="EOE">'
            f'<h2>{name}</h2><h3>From the set</h3>Edge of Eternities (EOE)<h3 class="mt-3">Theme</h3>Stations'
            f'<h3 class="mt-3">Card count</h3>{count}<ul>' + "".join(card(*c) for c in cards) + "</ul>"
            + (f'<h3>Random slots</h3><table>{rows}</table>' if slots else "") + "</div>")


GOOD = [(20, "mythic", 1, "Dawnsire"), (80, "rare", 2, "Sunstar Chaplain"), (100, "common", 3, "Starfighter Pilot")]
SLOTS = [[(20, "mythic", 1, "Dawnsire"), (80, "rare", 2, "Sunstar Chaplain")]]


def test_parse_a_packet():
    [p] = jp.parse(packet("STATIONS", 2, GOOD, SLOTS))
    assert (p["name"], p["set"], p["colors"], p["count"], p["theme"]) == ("STATIONS", "EOE", "WR", 2, "Stations")
    assert [c["grp_id"] for c in p["cards"]] == [1, 2, 3] and p["cards"][0]["rarity"] == "mythic"
    assert [[c["pct"] for c in s] for s in p["slots"]] == [[20, 80]] and p["complete"]


def test_odds_that_do_not_add_up_mark_the_packet_incomplete():
    [p] = jp.parse(packet("STATIONS", 3, GOOD, SLOTS))  # says 3 cards, lists 2
    assert not p["complete"] and "add up to 2" in p["problems"][0]
    [q] = jp.parse(packet("STATIONS", 2, GOOD, [[(20, "mythic", 1, "Dawnsire"), (70, "rare", 2, "Sunstar Chaplain")]]))
    assert not q["complete"]


def test_a_changed_layout_is_an_error():
    with pytest.raises(jp.PacketPageError):
        jp.parse("<html>nothing here</html>")


def test_read_only_when_arena_and_the_lists_disagree(monkeypatch):
    monkeypatch.setattr(jp, "fetch", lambda: packet("STATIONS", 2, GOOD, SLOTS))
    names = {("EOE", "STATIONS"): "Stations", ("MSH", "BLINK"): "Blink"}
    assert jp.due(names, None)
    data = jp.refresh(names, None)
    assert data["checked_for"] == []  # MSH was in Arena before the first read: not Jump In!
    later = (datetime.now(timezone.utc) + timedelta(days=30)).timestamp()
    assert not jp.due(names, data, now=later)  # everything matches: never read again
    more = {**names, ("EOE", "COSMIC"): "Cosmic"}
    assert jp.mismatch(more, data) == ["Cosmic (EOE): not listed"] and jp.due(more, data)  # new: at once
    data = jp.refresh(more, data)  # the page has not caught up yet
    assert data["checked_for"] == ["Cosmic (EOE): not listed"]
    soon = (datetime.now(timezone.utc) + timedelta(hours=2)).timestamp()
    assert not jp.due(more, data, now=soon) and jp.due(more, data, now=later)  # then daily
    assert jp.due({**more, ("NEW", "ODD"): "Odd"}, data, now=soon)  # another new one: at once again


def test_an_incomplete_list_is_a_mismatch():
    data = {"fetched_at": datetime.now(timezone.utc).isoformat(), "arena_sets": ["EOE"],
            "packets": [{"set": "EOE", "name": "STATIONS", "complete": False}], "checked_for": []}
    assert jp.mismatch({("EOE", "STATIONS"): "Stations"}, data) == ["Stations (EOE): incomplete"]
