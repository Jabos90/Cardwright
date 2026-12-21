"""Mythic rates from Wizards' drop-rate page (a made-up page of the same shape, tests/data/arena.py)."""

import pytest

from cardwright.core.boosters import FALLBACK_MYTHIC, slots
from cardwright.carddb import Rarity
from cardwright.sources import drop_rates as d

from conftest import SAMPLES

PAGE = SAMPLES / "drop-rates.html"


@pytest.fixture(scope="module")
def page():
    return PAGE.read_text(encoding="utf-8")


def test_parse_reads_both_lists(page):
    rates = d.parse(page)
    assert rates["dominaria"] == 8.0 and rates["final fantasy"] == 8.4 and rates["star trek"] == 7.4
    assert rates["tarkir dragonstorm"] == 7.0 and rates["pioneer masters"] == 5.4 and rates["lost caverns of ixalan"] == 6.8


def test_names_match_arena_names(page):
    names = {"FIN": ["Magic: The Gathering® — FINAL FANTASY", "FINAL FANTASY"], "LCI": ["The Lost Caverns of Ixalan"],
             "SPM": ["Marvel's Spider-Man"], "XYZ": ["A Set Not Out Yet"]}
    assert d.match(d.parse(page), names) == {"FIN": 8.4, "LCI": 6.8, "SPM": 8.1}


def test_disagreeing_copies_fall_back():
    block = "Rares may upgrade to a mythic rare: " + " ".join(f"At a rate of approximately 1:7 for Sets: S{i}," for i in range(12))
    page = f"<p>{block} At a rate of approximately 1:8 for Sets: Clash</p><p>{block} At a rate of approximately 1:9 for Sets: Clash</p>"
    assert "clash" not in d.parse(page) and d.parse(page)["s1"] == 7.0


def test_broken_page_is_an_error():
    with pytest.raises(d.DropRatePageError):
        d.parse("<html>nothing</html>")


def test_due_only_when_a_set_lacks_a_rate():
    assert d.due({"AAA"}, None)
    stored = {"rates": {"AAA": 7.0}, "fetched_at": "2026-12-18T00:00:00+00:00", "checked_for": []}
    assert not d.due({"AAA"}, stored)
    assert d.due({"AAA", "NEW"}, stored)  # a new set: at once
    stored["checked_for"] = ["NEW"]
    assert not d.due({"AAA", "NEW"}, stored, now=stored and 1797552000 + 3600)  # checked an hour ago


def test_slots_use_the_sets_rate():
    assert slots("FIN", {"FIN": 8.4})[Rarity.MYTHIC] == pytest.approx(1 / 8.4)
    assert slots("NEW", {})[Rarity.MYTHIC] == pytest.approx(1 / FALLBACK_MYTHIC)
