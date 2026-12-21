"""Restart behaviour and a memory scan at the main menu, on the made-up logs (tests/data/arena.py)."""

import pytest

from cardwright.logparse import iter_messages, parse_files, read_lines

from conftest import SAMPLES


def need(name):
    return SAMPLES / name


def test_relaunch_resends_all_decks_and_restarts_seq_id():
    st = parse_files(need("Player-2.log"))
    assert len(st.decks) == 8 and all(d.zones is not None for d in st.decks.values())
    assert st.inventory.seq_id == 1


def test_memory_scan_matches_log_at_startup():
    """The inventory after the relaunch, as the reader sees it at the main menu."""
    st = parse_files(need("Player-2.log"))
    inv = st.inventory  # a craft in the session before (Player-actions.log) shows only now: 68 -> 67 commons
    assert inv.wildcards == {"common": 67, "uncommon": 27, "rare": 1, "mythic": 0}
    assert (inv.gold, inv.gems) == (3770, 640)
    assert [(b["CollationId"], b["Count"]) for b in inv.boosters] == [(100055, 1)]
