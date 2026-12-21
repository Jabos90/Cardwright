"""A scan (made-up, tests/data/arena.py) checked against the log and the decks."""

import pytest

from cardwright.core.needs import deck_needs, owned_by_name
from cardwright.logparse import parse_files
from cardwright.sources.memory import calibrate, parse_output

from conftest import SAMPLES


@pytest.fixture(scope="module")
def scan(card_db):
    return parse_output((SAMPLES / "scan-test.json").read_text(encoding="utf-8"), card_db)


@pytest.fixture(scope="module")
def session_log():
    return parse_files(SAMPLES / "Player-2.log")


def test_scan_matches_log(scan, session_log):
    assert len(scan.counts) == 174
    assert calibrate(scan, session_log.inventory) == []


def test_session_cards_owned(scan, card_db):
    owned = owned_by_name(scan.counts, card_db)
    assert owned["NEO Common 12"] == 1 and "NEO Common 13" not in owned
    assert owned["Geological Appraiser"] == 2  # the rebalanced printing counts as the original's


def test_a_brawl_deck_misses_what_is_not_owned(scan, session_log, card_db):
    owned = owned_by_name(scan.counts, card_db)
    deck = next(d for d in session_log.decks.values() if d.name == "Test Brawl")
    needs = deck_needs(deck, owned, card_db)
    assert needs.missing_cards == needs.missing_copies == 8  # NEO Common 13 to 20
