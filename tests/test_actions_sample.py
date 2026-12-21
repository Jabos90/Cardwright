"""A session in the made-up logs (tests/data/arena.py), shaped like one the user ran on
2026-12-15 (docs/game-actions.md): a booster opened and a common crafted, which leave no trace in
the log, then a deck created, renamed and edited at 16:41 UTC and deleted at 16:42.
"""

import pytest

from cardwright.logparse import iter_messages, parse_files, read_lines

from conftest import SAMPLES


@pytest.fixture(scope="module")
def actions_log():
    return SAMPLES / "Player-actions.log"


def test_deck_lifecycle(actions_log):
    msgs = [m for m in iter_messages(read_lines(actions_log)) if m.name.startswith("Deck")]
    upserts = [m.payload["ActionType"] for m in msgs if m.kind == "request" and m.name == "DeckUpsertDeckV3"]
    assert upserts == ["CreatedNew", "Updated", "Updated"]
    deletes = [m for m in msgs if m.name == "DeckDeleteDeck"]
    assert [m.kind for m in deletes] == ["request", "response"]
    assert deletes[1].payload == {"_text": "Success"}
    assert deletes[0].request_id == deletes[1].request_id


def test_final_decks_match_start(actions_log):
    st = parse_files(actions_log)
    start = next(m for m in iter_messages(read_lines(actions_log)) if m.name == "StartHook")
    assert set(st.decks) == {s["DeckIdInternal"] for s in start.payload["DeckSummaries"]}
    assert st.warnings == [] and st.pending_deck_requests == {}


def test_inventory_matches_user_notes(actions_log):
    # 68 / 27 / 1 / 0 before the booster and the craft.
    st = parse_files(actions_log)
    assert st.inventory.wildcards == {"common": 68, "uncommon": 27, "rare": 1, "mythic": 0}


def test_booster_and_craft_are_not_logged(actions_log):
    st = parse_files(actions_log)
    assert st.card_gains == [] and st.style_gains == []


def test_timestamps_are_utc(actions_log):
    create = next(m for m in iter_messages(read_lines(actions_log))
                  if m.kind == "response" and m.name == "DeckUpsertDeckV3")
    assert (create.timestamp.hour, create.timestamp.minute) == (16, 41)  # the log's times are UTC
