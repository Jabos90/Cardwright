"""The memory source's own checks, on canned reader output (no client process involved)."""

import json

import arena
import pytest

from cardwright.logparse import Inventory
from cardwright.sources.memory import ReaderError, calibrate, parse_output


def out(counts: dict, **inv) -> str:
    inventory = {"wildcards": {"common": 68, "uncommon": 27, "rare": 1, "mythic": 0},
                 "gold": 100, "gems": 5, "vault_progress": 1.5, **inv}
    return json.dumps({"ok": True, "taken_at": 1_765_811_000, "elapsed_ms": 900, "reads": 1234,
                       "inventory": inventory, "boosters": [], "checks": [],
                       "counts": {str(k): v for k, v in counts.items()}})


def test_valid_output(card_db):
    snap = parse_output(out({75521: 2}), card_db)
    assert snap.counts == {75521: 2} and snap.arena_build == arena.DATA_VERSION
    assert snap.checks[-1]["name"] == "known_cards"


def test_unknown_card_id_is_rejected(card_db):
    with pytest.raises(ReaderError) as e:
        parse_output(out({75521: 2, 999_999_999: 1}), card_db)
    assert e.value.check == "known_cards"


def test_reader_failure_is_raised(card_db):
    raw = json.dumps({"ok": False, "failed_check": "walk", "error": "chain broke", "checks": []})
    with pytest.raises(ReaderError) as e:
        parse_output(raw, card_db)
    assert e.value.check == "walk"


def test_garbage_output_is_rejected(card_db):
    with pytest.raises(ReaderError):
        parse_output("not json", card_db)


def test_calibration(card_db):
    snap = parse_output(out({75521: 2}), card_db)
    log_inv = Inventory(gold=100, gems=5, wildcards={"common": 68, "uncommon": 27, "rare": 1, "mythic": 0})
    assert calibrate(snap, log_inv) == []
    log_inv.wildcards["common"] = 69
    assert calibrate(snap, log_inv) == ["common wildcards: memory 68, log 69"]
