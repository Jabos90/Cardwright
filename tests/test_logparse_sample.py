"""Log facts on the made-up logs (tests/data/arena.py), shaped like Arena's."""

from collections import Counter

from cardwright.logparse import ZONES


def test_decks(log_state):
    decks = log_state.decks
    assert len(decks) == 8
    assert all(d.zones is not None for d in decks.values())
    assert Counter(d.format for d in decks.values()) == {
        "HistoricBrawl": 2, "Standard": 3, "Alchemy": 1, "TraditionalExplorer": 1,
        "HistoricBrawlWithAllowList_20260825": 1,
    }


def test_deck_entries_resolve(log_state, card_db):
    entries, ids = 0, set()
    for d in log_state.decks.values():
        for z in ZONES:
            entries += len(d.zones[z])
            ids.update(d.zones[z])
    # One deck lists a card twice in one zone: the parser merges the two entries
    # (see test_raw_entries_in_first_start_hook).
    assert entries == 39
    assert len(ids) == 39
    assert len({card_db.name_of(g) for g in ids}) == 38  # two Shock printings; name_of raises if unresolved


def test_brawl_decks_have_one_commander(log_state):
    brawl = [d for d in log_state.decks.values() if d.format == "HistoricBrawl"]
    assert brawl and all(sum(d.zones["CommandZone"].values()) == 1 for d in brawl)


def test_inventory(log_state):
    inv = log_state.inventory
    assert set(inv.wildcards) == {"common", "uncommon", "rare", "mythic"}
    assert all(isinstance(v, int) and v >= 0 for v in inv.wildcards.values())


def test_card_metadata(log_state):
    assert log_state.non_craftable == {300090, 300081}
    assert log_state.non_collectible == {300053, 98594, 98591}


def test_gains(log_state, card_db):
    assert [(g.source, g.set_code, g.card_added) for g in log_state.card_gains] == [("EventReward", "WOE", True)]
    assert card_db.get(log_state.card_gains[0].grp_id).set_code == "WOE"
    assert len(log_state.style_gains) == 1
    assert all(g.timestamp is not None for g in log_state.card_gains + log_state.style_gains)


def test_no_warnings(log_state):
    assert log_state.warnings == []


def test_raw_entries_in_first_start_hook(sample_log):
    from cardwright.logparse import iter_messages, read_lines

    first = next(m for m in iter_messages(read_lines(sample_log)) if m.name == "StartHook")
    raw = [e for d in first.payload["DecksInternal"].values() for z in ZONES for e in d.get(z) or []]
    assert len(raw) == 40


def test_precons_are_untouched_preset_names(log_state):
    decks = log_state.decks.values()
    assert sum(d.is_precon for d in decks) == 2
    assert all(d.loc_key.startswith("Decks/Precon/") for d in decks if d.is_precon)


def test_the_report_excerpt_reads_like_the_whole_log(sample_log):
    """A bug report keeps only the part of Arena's log Cardwright reads: it parses the same."""
    from dataclasses import fields, is_dataclass, replace
    from cardwright.logparse import excerpt, parse_log, read_lines

    def same(v):  # without the line numbers
        if is_dataclass(v) and not isinstance(v, type):
            lines = {f.name: 0 for f in fields(v) if f.name in ("line_no", "source_line")}
            return replace(v, **lines) if lines else v
        if isinstance(v, dict):
            return {k: same(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [same(x) for x in v]
        return v
    noise = [b"[UnityCrossThreadLogger]12/15/2026 10:00:00 AM\r\n",
             b'{ "greToClientEvent": { "playerName": "Someone", "MatchGameRoomStateType_Playing": 1 } }\r\n',
             b'[UnityCrossThreadLogger]==> GetPlayerCards {"id":"1","request":"{\\"screenName\\":\\"Someone\\"}"}\r\n',
             b"Some other line Arena writes\r\n"]
    lines = noise + list(read_lines(sample_log))
    whole = parse_log(lines)
    part = list(excerpt(lines))
    assert not any(b"Someone" in x or b"Some other" in x for x in part)
    assert b"[UnityCrossThreadLogger]==> GetPlayerCards\n" in part  # the request's name alone
    kept = parse_log(part)
    for f in fields(whole):
        if f.name not in ("warnings", "pending_deck_requests"):  # these name line numbers
            assert same(getattr(kept, f.name)) == same(getattr(whole, f.name)), f.name
    assert len(kept.warnings) == len(whole.warnings)
