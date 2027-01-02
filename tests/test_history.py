"""Own database, History entries and the log watcher (docs/plan-local-data-and-history.md)."""

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from cardwright import server, workspace
from cardwright.core.history import change, record
from cardwright.logparse import Deck
from cardwright.sources.memory import parse_output
from cardwright.store import Store
from conftest import SAMPLES


@pytest.fixture
def snap(card_db):
    return parse_output((SAMPLES / "scan-test.json").read_text(encoding="utf-8"), card_db)


def test_store_decks_sync(tmp_path):
    st = Store(tmp_path / "x.db")
    a = Deck("a", "A", "", {"Format": "HistoricBrawl"}, {"MainDeck": {1: 1}}, 0)
    b = Deck("b", "B", "", {}, None, 0)
    st.sync_decks({"a": a, "b": b}, full=True)
    assert st.decks()["a"].zones == {"MainDeck": {1: 1}} and st.decks()["b"].zones is None
    st.sync_decks({"a": a}, full=False)  # partial log: nothing deleted
    assert set(st.decks()) == {"a", "b"}
    st.sync_decks({"a": a}, full=True)  # full deck list: b is gone
    assert set(st.decks()) == {"a"}


def test_pack_opening_entry(card_db, snap):
    g = next(g for g in snap.counts)
    after = replace(snap, counts={**snap.counts, g: snap.counts[g] + 1},
                    boosters=[{"collation_id": 100055, "count": 0}], vault_progress=snap.vault_progress + 0.5)
    before = replace(snap, boosters=[{"collation_id": 100055, "count": 1}])
    e = change(record(before, after, card_db), card_db, {"100055": "EOE"})
    assert e["title"] == "Opened 1 pack" and e["packs"] == [] and e["vault"] == 0.5
    assert [b["set"] for b in e["opened"]] == ["EOE"]


def test_reconstruct_two_packs(card_db, snap):
    """Two packs of one set: the mythic and the rare go to different packs, the empty common and
    uncommon slots explain the vault change, and a pack of unknown set is named from its cards."""
    from cardwright.core.boosters import pack_set
    def pick(code, rarity, n):
        return [c.grp_id for c in card_db.by_id.values()
                if pack_set(c) == code and int(c.rarity) == rarity and snap.counts.get(c.grp_id, 0) < 3][:n]
    got = pick("EOE", 5, 1) + pick("EOE", 4, 1) + pick("EOE", 3, 3) + pick("EOE", 2, 9) + pick("DSK", 4, 1) + pick("DSK", 2, 5)
    counts = dict(snap.counts)
    for g in got:
        counts[g] = counts.get(g, 0) + 1
    before = replace(snap, boosters=[{"collation_id": 100055, "count": 2}, {"collation_id": 1, "count": 1}])
    after = replace(snap, counts=counts, boosters=[], vault_progress=snap.vault_progress + 0.1 + 0.3 + 0.6)
    e = change(record(before, after, card_db), card_db, {"100055": "EOE"})
    assert e["title"] == "Opened 3 packs" and e["vault_matches"]
    packs = {b["set"]: [] for b in e["opened"]}
    for b in e["opened"]:
        packs[b["set"]].append(b)
    assert len(packs["EOE"]) == 2 and len(packs["DSK"]) == 1
    for b in e["opened"]:
        rares = [c for c in b["cards"] if c["rarity"] in ("rare", "mythic")]
        assert len(rares) == 1 and len(b["cards"]) + sum(b["hidden"].values()) == 8


def test_copies_over_several_packs_are_numbered(card_db, snap):
    """Five packs give one unowned common five times: the first four are copies 1-4 (only the
    first NEW), the fifth was past four, so it shows as vault progress."""
    from cardwright.core.boosters import pack_set
    owned = {card_db.canonical_name(g) for g in snap.counts}
    c = next(c for c in card_db.by_id.values() if pack_set(c) and int(c.rarity) == 2
             and card_db.canonical_name(c.grp_id) not in owned)
    g = c.grp_id
    before = replace(snap, boosters=[{"collation_id": 100055, "count": 5}])
    after = replace(snap, counts={**snap.counts, g: 4}, boosters=[], vault_progress=snap.vault_progress + 0.1)
    e = change(record(before, after, card_db), card_db, {"100055": pack_set(c)})
    lines = [(c["owned"], c["new"]) for b in e["opened"] for c in b["cards"] if c["grp_id"] == g]
    assert lines == [(1, True), (2, False), (3, False), (4, False)]
    assert sum(b["hidden"].get("common", 0) for b in e["opened"]) >= 1


def test_track_wildcards_are_in_no_pack(card_db, snap):
    """The track passed 8 (uncommon) and 11 (rare) in 7 packs: those wildcards are the track's;
    another uncommon wildcard can still be a pack's."""
    before = replace(snap, boosters=[{"collation_id": 100055, "count": 7}], wc_track_position=6)
    after = replace(snap, boosters=[], wc_track_position=13,
                    wildcards={**snap.wildcards, "rare": snap.wildcards["rare"] + 1,
                               "uncommon": snap.wildcards["uncommon"] + 2})
    e = change(record(before, after, card_db), card_db, {"100055": "EOE"})
    assert e["track"] == {"uncommon": 1, "rare": 1}
    assert sum(b["wildcards"].get("uncommon", 0) for b in e["opened"]) == 1
    assert not any(b["wildcards"].get("rare") for b in e["opened"])


def test_a_land_of_an_opened_set_goes_in_its_pack(card_db, snap):
    land = next(c for c in card_db.by_id.values() if int(c.rarity) == 1 and c.set_code == "TRK")
    before = replace(snap, boosters=[{"collation_id": 100064, "count": 1}])
    after = replace(snap, counts={**snap.counts, land.grp_id: snap.counts.get(land.grp_id, 0) + 1}, boosters=[])
    e = change(record(before, after, card_db), card_db, {"100064": "TRK"})
    assert e["cards"] == [] and [c["grp_id"] for c in e["opened"][0]["cards"]] == [land.grp_id]
    # the land takes a common slot: a pack is still 8 cards
    b = e["opened"][0]
    assert len(b["cards"]) + sum(b["hidden"].values()) + sum(b["wildcards"].values()) <= 8


def test_a_pack_type_is_learned_from_its_opening(card_db, snap):
    from cardwright.core.boosters import pack_set
    from cardwright.core.history import learn_collations
    got = [c.grp_id for c in card_db.by_id.values() if pack_set(c) == "GRN" and int(c.rarity) == 2
           and snap.counts.get(c.grp_id, 0) < 3][:5]
    counts = dict(snap.counts)
    for g in got:
        counts[g] = counts.get(g, 0) + 1
    before = replace(snap, boosters=[{"collation_id": 100009, "count": 1}])
    after = replace(snap, counts=counts, boosters=[{"collation_id": 100009, "count": 0}])
    assert learn_collations(record(before, after, card_db), card_db, {"100055": "EOE"}) == {"100009": "GRN"}
    # two unknown types opened together: learned only once one of them is known
    dsk = [c.grp_id for c in card_db.by_id.values() if pack_set(c) == "DSK" and int(c.rarity) == 2
           and snap.counts.get(c.grp_id, 0) < 3][:5]
    both = dict(counts)
    for g in dsk:
        both[g] = both.get(g, 0) + 1
    b2 = replace(snap, boosters=[{"collation_id": 100009, "count": 1}, {"collation_id": 7, "count": 1}])
    a2 = replace(snap, counts=both, boosters=[{"collation_id": 100009, "count": 0}, {"collation_id": 7, "count": 0}])
    assert learn_collations(record(b2, a2, card_db), card_db, {}) == {}
    assert learn_collations(record(b2, a2, card_db), card_db, {"100009": "GRN"}) == {"7": "DSK"}
    # a known pack type is not learned again
    assert learn_collations(record(before, after, card_db), card_db, {"100009": "GRN"}) == {}


def _rares(card_db, snap, code, n, rarity=4):
    from cardwright.core.boosters import pack_set
    return [c.grp_id for c in card_db.by_id.values()
            if pack_set(c) == code and int(c.rarity) == rarity and snap.counts.get(c.grp_id, 0) == 0][:n]


def _opening(card_db, snap, got, boosters):
    counts = dict(snap.counts)
    for g in got:
        counts[g] = counts.get(g, 0) + 1
    return record(replace(snap, boosters=[{"collation_id": c, "count": n} for c, n in boosters.items()]),
                  replace(snap, counts=counts, boosters=[]), card_db)


def test_a_golden_pack_is_of_no_set(card_db, snap):
    """Six rares and mythics of several sets are one Golden Pack, never a pack of one of the sets."""
    from cardwright.core.collations import FIXED
    from cardwright.core.history import learn_collations
    got = _rares(card_db, snap, "EOE", 3) + _rares(card_db, snap, "DSK", 2) + _rares(card_db, snap, "GRN", 1)
    assert len(got) == 6
    rec = _opening(card_db, snap, got, {900980: 1})
    for known in (FIXED, learn_collations(rec, card_db, {})):
        assert known == {"900980": "GOLDEN"}
        e = change(rec, card_db, known)
        assert e["title"] == "Opened 1 pack" and e["cards"] == []
        assert [b["set"] for b in e["opened"]] == ["GOLDEN"]
        assert sorted(c["grp_id"] for c in e["opened"][0]["cards"]) == sorted(got)
        assert all(c["new"] and c["delta"] == 1 for c in e["opened"][0]["cards"])


def test_a_golden_pack_opened_with_another(card_db, snap):
    """The other pack keeps its one rare and its commons; the Golden Pack gets the other rares."""
    from cardwright.core.boosters import pack_set
    rares = _rares(card_db, snap, "EOE", 3) + _rares(card_db, snap, "DSK", 4)
    commons = [c.grp_id for c in card_db.by_id.values() if pack_set(c) == "EOE" and int(c.rarity) == 2
               and snap.counts.get(c.grp_id, 0) < 3][:5]
    assert len(rares) == 7 and len(commons) == 5
    e = change(_opening(card_db, snap, rares + commons, {900980: 1, 100055: 1}), card_db,
               {"900980": "GOLDEN", "100055": "EOE"})
    assert e["cards"] == [] and {b["set"]: len(b["cards"]) for b in e["opened"]} == {"EOE": 6, "GOLDEN": 6}


def test_a_mixed_opening_teaches_no_set(card_db, snap):
    from cardwright.core.history import learn_collations
    got = _rares(card_db, snap, "EOE", 2) + _rares(card_db, snap, "DSK", 1)
    assert learn_collations(_opening(card_db, snap, got, {7: 1}), card_db, {}) == {}


def test_craft_entry(card_db, snap):
    new = next(c.grp_id for c in card_db.by_id.values() if c.is_primary and c.grp_id not in snap.counts and c.rarity == 4)
    after = replace(snap, counts={**snap.counts, new: 1}, wildcards={**snap.wildcards, "rare": snap.wildcards["rare"] - 1})
    e = change(record(snap, after, card_db), card_db, {})
    assert e["title"] == "Crafted 1 card" and e["wildcards"] == {} and e["cards"][0]["new"]


def test_scan_stored_only_when_changed(monkeypatch, snap):
    raw = (SAMPLES / "scan-test.json").read_text(encoding="utf-8")
    monkeypatch.setattr(workspace, "SCANS", workspace.DATA / "none")  # empty database
    ws = workspace.Workspace.load()
    monkeypatch.setattr(workspace, "run_reader", lambda: raw)
    assert ws.scan_now("manual") is True
    shown = ws.scanned_at
    assert ws.scan_now("BoosterChamber") is False  # same collection: not stored again
    assert len(workspace.store().scans()) == 1 and ws.checked_at
    assert ws.scanned_at == shown  # a quiet scan that found nothing stays secret
    changes = workspace.store().changes()
    assert len(changes) == 1 and changes[0][3]["baseline"]  # the first scan: History's starting point


def test_change_records_kept_and_built(monkeypatch, snap):
    """Each stored scan gets a compact change record; scans stored before records existed get
    theirs built when History is first shown."""
    first = json.loads((SAMPLES / "scan-test.json").read_text(encoding="utf-8"))
    g = next(iter(first["counts"]))
    second = {**first, "taken_at": first["taken_at"] + 60, "counts": {**first["counts"], g: first["counts"][g] + 1}}
    monkeypatch.setattr(workspace, "SCANS", workspace.DATA / "none")
    ws = workspace.Workspace.load()
    outputs = iter([json.dumps(first), json.dumps(second)])
    monkeypatch.setattr(workspace, "run_reader", lambda: next(outputs))
    ws.scan_now("manual")
    ws.scan_now("BoosterChamber")
    db = workspace.store()
    rec = db.changes()[1][3]
    assert rec["counts"] == {g: [first["counts"][g], first["counts"][g] + 1]}  # only what changed
    db.con.execute("DELETE FROM changes")  # as if stored by an older version
    entries = ws.history()["entries"]
    assert len(db.changes()) == 2 and entries[1]["baseline"] and entries[0]["cards"][0]["grp_id"] == int(g)


def test_watcher_scans_after_leaving_pack_view(tmp_path, monkeypatch):
    log = tmp_path / "Player.log"
    log.write_text("[UnityCrossThreadLogger]start\n", encoding="utf-8")
    monkeypatch.setattr(workspace, "USE_ARENA", True)
    monkeypatch.setattr(workspace, "ARENA_LOGS", tmp_path)
    calls = []
    visits = []
    monkeypatch.setattr(server, "scan", lambda trigger, quiet=False, visit=None:
                        calls.append(trigger) or visits.append(visit) or (True, None))
    monkeypatch.setattr(server, "reload", lambda: None)
    fake = workspace.Workspace(checked_at=datetime.now(timezone.utc).isoformat(),
                               log_started=datetime.now(timezone.utc) - timedelta(hours=1))
    monkeypatch.setattr(server, "workspace", lambda: fake)
    w = server.Watcher(auto_scan=True)
    w.tick()  # start at the end of the log; the stored scan is newer than the session
    with open(log, "a", encoding="utf-8") as f:
        for frm, to in [("Home", "BoosterChamber"), ("BoosterChamber", "Home"), ("Home", "Profile")]:
            f.write('[UnityCrossThreadLogger]Client.SceneChange ' + json.dumps({"fromSceneName": frm, "toSceneName": to}) + "\n")
    w.tick()
    assert calls == ["BoosterChamber"] and visits == [None]
    # the deck views: deck builder, deck list, collection, then home: two scans of one visit
    with open(log, "a", encoding="utf-8") as f:
        for frm, to in [("Profile", "DeckListViewer"), ("DeckListViewer", "DeckBuilder"), ("DeckBuilder", "DeckListViewer"),
                        ("DeckListViewer", "DeckBuilder"), ("DeckBuilder", "Home"), ("Home", "DeckBuilder"), ("DeckBuilder", "Home")]:
            f.write('[UnityCrossThreadLogger]Client.SceneChange ' + json.dumps({"fromSceneName": frm, "toSceneName": to}) + "\n")
    w.tick()
    assert calls[1:] == ["DeckBuilder"] * 3 and visits[1] and visits[1] == visits[2] and visits[3] != visits[1]
    calls[:] = calls[:1]
    off = server.Watcher(auto_scan=False)
    off.tick()
    with open(log, "a", encoding="utf-8") as f:
        f.write('[UnityCrossThreadLogger]Client.SceneChange {"fromSceneName":"BoosterChamber","toSceneName":"Home"}\n')
    off.tick()
    assert calls == ["BoosterChamber"]  # automatic scans off: nothing ran


def test_printing_for_hover(card_db):
    ws = workspace.Workspace.load()
    g = ws.printing("Stomping Ground", "EOE")
    assert card_db.by_id[g].set_code == "EOE" and card_db.by_id[g].is_primary
    assert ws.printing("No Such Card") is None
    brawl = [r for r in ws.decks() if "Brawl" in (r["format"] or "") and r["error"] is None]
    assert brawl and all(r["commander"] in card_db.by_id for r in brawl)


def test_missing_cards_are_listed_per_deck():
    rows = [r for r in workspace.Workspace.load().decks() if r["error"] is None]
    assert any(r["missing_cards"] for r in rows)
    for r in rows:
        cards = [c for v in r["missing"].values() for c in v]
        assert len({name for name, _ in cards}) == len(cards) == r["missing_cards"]
        assert sum(n for _, n in cards) == r["missing_copies"]
        assert {k: sum(n for _, n in v) for k, v in r["missing"].items() if v} == r["missing_by_rarity"]


def _start_with_old_scan(tmp_path, monkeypatch, results):
    log = tmp_path / "Player.log"
    log.write_text("[UnityCrossThreadLogger]start\n", encoding="utf-8")
    monkeypatch.setattr(workspace, "USE_ARENA", True)
    monkeypatch.setattr(workspace, "ARENA_LOGS", tmp_path)
    calls = []
    results = iter(results)
    monkeypatch.setattr(server, "scan", lambda trigger, quiet=False: calls.append((trigger, quiet)) or next(results))
    monkeypatch.setattr(server, "reload", lambda: None)
    fake = workspace.Workspace(checked_at=(datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
                               log_started=datetime.now(timezone.utc) - timedelta(hours=1))
    monkeypatch.setattr(server, "workspace", lambda: fake)
    return log, calls, server.Watcher(auto_scan=True)


def test_start_scans_at_once_when_the_game_runs(tmp_path, monkeypatch):
    """Cardwright started after Arena, the last scan older than Arena's session: one scan at once."""
    log, calls, w = _start_with_old_scan(tmp_path, monkeypatch, [(True, None)])
    w.tick(); w.tick()
    assert calls == [("session", False)]


def test_start_waits_for_the_log_when_the_game_is_closed_or_not_ready(tmp_path, monkeypatch):
    """Closed: one try, then nothing until Arena writes to its log. Not logged in yet: the same."""
    for first in ((False, "process_running"), (False, "walk")):
        log, calls, w = _start_with_old_scan(tmp_path, monkeypatch, [first, (True, None)])
        w.tick(); w.tick(); w.tick()
        assert calls == [("session", False)]  # the one try at start, no retries
        with open(log, "a", encoding="utf-8") as f:
            f.write("[UnityCrossThreadLogger]StartHook\n")
        w.tick()
        assert calls == [("session", False)] * 2


def test_login_starts_session_scan_retries(tmp_path, monkeypatch):
    """A new Player.log (the game launched) is only noted; the login (StartHook) starts the session
    scan at once, retried every few seconds until it passes. Repeated StartHook lines of the same
    login do not scan again."""
    log = tmp_path / "Player.log"
    log.write_text("old session\n", encoding="utf-8")
    monkeypatch.setattr(workspace, "USE_ARENA", True)
    monkeypatch.setattr(workspace, "ARENA_LOGS", tmp_path)
    monkeypatch.setattr(server, "reload", lambda: None)
    fake = workspace.Workspace(checked_at=datetime.now(timezone.utc).isoformat())
    monkeypatch.setattr(server, "workspace", lambda: fake)
    results = iter([(False, "walk"), (False, "walk"), (True, None)])
    calls = []
    monkeypatch.setattr(server, "scan", lambda trigger, quiet=False: calls.append(trigger) or next(results))
    clock = [1000.0]
    monkeypatch.setattr(server.time, "monotonic", lambda: clock[0])
    w = server.Watcher(auto_scan=True)
    w.tick()
    log.unlink()
    log.write_text("new\n", encoding="utf-8")  # a different file: Arena started
    w.tick()
    assert calls == []  # launched, not logged in: nothing to read yet

    def write(line):
        with open(log, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    write("==> StartHook {}")
    w.tick()
    assert calls == ["session"]  # at once
    write("<== StartHook {}")
    w.tick()
    assert calls == ["session"]  # already trying; next try after RETRY
    clock[0] += server.Watcher.RETRY
    w.tick()
    clock[0] += server.Watcher.RETRY
    w.tick()
    assert calls == ["session"] * 3 and not w.session_pending
    write("<== StartHook {}")  # the same login, seconds later
    clock[0] += 5
    w.tick()
    assert calls == ["session"] * 3


def test_only_newest_scans_kept(monkeypatch):
    """Full scans past the newest KEEP_SCANS are deleted once their change records exist; History
    keeps every entry."""
    first = json.loads((SAMPLES / "scan-test.json").read_text(encoding="utf-8"))
    g = next(iter(first["counts"]))
    outs = [json.dumps({**first, "taken_at": first["taken_at"] + 60 * i,
                        "counts": {**first["counts"], g: first["counts"][g] + i}}) for i in range(8)]
    monkeypatch.setattr(workspace, "SCANS", workspace.DATA / "none")
    ws = workspace.Workspace.load()
    it = iter(outs)
    monkeypatch.setattr(workspace, "run_reader", lambda: next(it))
    for _ in outs:
        ws.scan_now("manual")
    db = workspace.store()
    assert db.scan_count() == workspace.KEEP_SCANS and len(db.changes()) == 8
    assert len(ws.history()["entries"]) == 8


def test_real_two_pack_opening(card_db):
    """2026-12-16: a Reality Fracture pack (1 rare, 3 uncommons, 3 commons and a common
    wildcard) and a Kamigawa: Neon Dynasty pack, vault unchanged. No slot is empty, and the
    uncommon wildcard from the wildcard track stays outside the packs."""
    rec = {"counts": {"106226": [3, 4], "106233": [1, 2], "106271": [1, 2], "106280": [3, 4], "106338": [1, 2],
                      "106467": [3, 4], "106484": [1, 2], "79492": [0, 1], "79506": [0, 1], "79528": [0, 1],
                      "79587": [0, 1], "79608": [0, 1], "79631": [0, 1], "79672": [0, 1], "79696": [0, 1]},
           "owned": {}, "wildcards": {"common": [67, 68], "uncommon": [27, 28]},
           "boosters": {"100063": [1, 0], "100027": [1, 0]}, "gold": [2020, 2020], "gems": [660, 660], "vault": [25.8, 25.8]}
    e = change(rec, card_db, {"100063": "FRA", "100027": "NEO"})
    assert e["title"] == "Opened 2 packs"
    assert all(not b["hidden"] for b in e["opened"])
    assert sum(len(b["cards"]) for b in e["opened"]) == 15
    fra = next(b for b in e["opened"] if b["set"] == "FRA")
    assert fra["wildcards"] == {"common": 1} and e["wildcards"] == {"common": 1, "uncommon": 1}  # tags add up every wildcard


def test_watcher_scans_after_a_reward(tmp_path, monkeypatch):
    """A claimed reward (an inventory change with a source) gets its own scan; paying an
    event's entry does not."""
    log = tmp_path / "Player.log"
    log.write_text("[UnityCrossThreadLogger]start\n", encoding="utf-8")
    monkeypatch.setattr(workspace, "USE_ARENA", True)
    monkeypatch.setattr(workspace, "ARENA_LOGS", tmp_path)
    calls = []
    monkeypatch.setattr(server, "scan", lambda trigger, quiet=False: calls.append(trigger) or (True, None))
    monkeypatch.setattr(server, "reload", lambda: None)
    fake = workspace.Workspace(checked_at=datetime.now(timezone.utc).isoformat(),
                               log_started=datetime.now(timezone.utc) - timedelta(hours=1))
    monkeypatch.setattr(server, "workspace", lambda: fake)
    w = server.Watcher(auto_scan=True)
    w.tick()
    with open(log, "a", encoding="utf-8") as f:
        f.write('{"Changes":[{"Source":"EventPayEntry","InventoryGold":-1000}]}\n')
        f.write('{"Changes":[{"Source":"CampaignGraphTieredRewardNode","Boosters":[]}]}\n')
    w.tick()
    assert calls == ["CampaignGraphTieredRewardNode"]


def test_a_failed_quiet_scan_is_tried_again(tmp_path, monkeypatch):
    """The collection cannot be read right after a match: the prize's scan is tried again until it
    passes, not left for the next login; tries end after a while, when a match starts and with the game."""
    log = tmp_path / "Player.log"
    log.write_text("[UnityCrossThreadLogger]start\n", encoding="utf-8")
    monkeypatch.setattr(workspace, "USE_ARENA", True)
    monkeypatch.setattr(workspace, "ARENA_LOGS", tmp_path)
    monkeypatch.setattr(server, "reload", lambda: None)
    fake = workspace.Workspace(checked_at=datetime.now(timezone.utc).isoformat(),
                               log_started=datetime.now(timezone.utc) - timedelta(hours=1))
    monkeypatch.setattr(server, "workspace", lambda: fake)
    calls, result = [], [(False, "walk")]
    monkeypatch.setattr(server, "scan", lambda trigger, quiet=False, visit=None: calls.append((trigger, visit)) or result[0])
    clock = [1000.0]
    monkeypatch.setattr(server.time, "monotonic", lambda: clock[0])
    w = server.Watcher(auto_scan=True)
    w.tick()

    def write(line):
        with open(log, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        w.tick()

    def wait(seconds):
        for _ in range(seconds):
            clock[0] += 1
            w.tick()
    write("<== EventClaimPrize {}")
    assert len(calls) == 1
    wait(1)
    assert len(calls) == 1  # not at once
    result[0] = (True, None)
    wait(1)
    assert calls == [("EventClaimPrize", None)] * 2
    wait(200)
    assert len(calls) == 2  # passed: done
    result[0] = (False, "walk")
    write('Client.SceneChange {"fromSceneName":"DeckBuilder","toSceneName":"Home"}')
    wait(200)
    assert len(calls) == 2 + 1 + len(w.AGAIN) and w.again is None  # given up after the last try
    assert calls[-1] == calls[2] and calls[2][1]  # the same visit each time
    n = len(calls)
    write("<== EventClaimPrize {}")
    write('{"stateType":"MatchGameRoomStateType_Playing"}')
    wait(200)
    assert len(calls) == n + 1  # a match started: no more tries
    write('{"stateType":"MatchGameRoomStateType_MatchCompleted"}\n<== EventClaimPrize {}')
    assert w.again  # the match is over: tried again as usual
    result[0] = (False, "process_running")
    n = len(calls)
    wait(200)
    assert len(calls) == n + 1  # Arena was closed: no more tries


def test_event_messages_capped_newest_first():
    msgs = {str(i): {"at": f"2026-12-{i:02d}", "name": "EventJoin", "text": "x" * 100} for i in range(1, 11)}
    kept = workspace._newest_within(msgs, 350)
    assert sorted(kept) == ["10", "8", "9"]


def test_plain_titles():
    from cardwright.core.history import plain_title
    assert plain_title([{"delta": 1}], {}) == "Received 1 card"
    assert plain_title([{"delta": 2}, {"delta": 1}], {}) == "Received 3 cards"
    assert plain_title([{"delta": 1}, {"delta": -1}], {}) == "Collection changed"
    assert plain_title([], {"rare": 1}) == "Collection changed"
    assert plain_title([], {}) == "Currency changed"


def test_cosmetics_learned_and_placed(card_db):
    from cardwright.core import cosmetics
    from cardwright.loc import Labels
    first = {"style:1.DA": {"kind": "style", "id": "1.DA", "art_id": 1}}
    later = {**first, "style:2.FF": {"kind": "style", "id": "2.FF", "art_id": 2}}
    latest = {**later, "sleeve:CardBack_X": {"kind": "sleeve", "id": "CardBack_X"}}
    gains = {}
    known = cosmetics.learn(None, [("2026-12-16T20:00:00+00:00", first), ("2026-12-17T00:03:20+00:00", later),
                                   ("2026-12-17T02:00:00+00:00", latest)], gains, {"style:2.FF": "EventReward"})
    assert known == set(latest) and set(gains) == {"sleeve:CardBack_X", "style:2.FF"}
    labels = Labels(events={"MWM_Momir": "Midweek Magic: Momir"}, cosmetics={"MainNav/DeckBuilder/Sleeves/CardBack_X": "X Sleeve"})
    claim = {"key": "c@t", "course": "c", "event": "MWM_Momir_20261215", "at": "2026-12-17T00:03:20+00:00",
             "cosmetics": ["style:2.FF"], "wins": 3, "losses": 3}
    entries = cosmetics.place([], list(gains.values()), [claim], {}, card_db, labels)
    ev = next(e for e in entries if e.get("event"))
    assert ev["title"] == "Played 'Midweek Magic: Momir'" and ev["event"]["prizes"][0]["cosmetic"] == "Style"
    other = next(e for e in entries if e.get("cosmetics"))
    assert other["title"] == "Received 1 sleeve" and other["cosmetics"][0]["name"] == "X Sleeve"
    # entries made here carry every field the page reads (a blank History otherwise, 2026-12-17)
    for e in (ev, other):
        assert e["packs"] == [] and e["wildcards"] == {} and e["cards"] == [] and e["vault"] == 0


def test_depth_art_uses_the_art_it_is_applied_to(card_db):
    base = next(iter(card_db.by_id))
    card_db.style_printings[(base, "OM1")] = 12345
    assert card_db.style_printing(base, "DA") is None  # the card's own art
    assert card_db.style_printing(base, "OM1_DA") == 12345 == card_db.style_printing(base, "OM1")


def test_store_purchase_titles():
    from cardwright.core.cosmetics import bought_title
    style = {"cosmetic": "Style"}
    assert bought_title({"title": "Currency changed", "gold": -500, "cosmetics": [style]}) == "Bought 1 style"
    assert bought_title({"title": "Bought 1 pack", "gems": -200, "cosmetics": [style, {"cosmetic": "Sleeve"}]}) \
        == "Bought 3 items"
    every = [style, {"cosmetic": "Sleeve"}, {"cosmetic": "Pet"}, {"cosmetic": "Emote"}]
    # an entry about something else takes no purchase (never one entry for two things)
    assert bought_title({"title": "Opened 1 pack", "gold": -1000, "cosmetics": every}) is None
    assert bought_title({"title": "Bought 1 pack", "gold": -1000, "cosmetics": every}) == "Bought 5 items"
    assert bought_title({"title": "Currency changed", "gold": -50, "cosmetics": [style, style]}) == "Bought 2 styles"
    assert bought_title({"title": "Currency changed", "gold": 50, "cosmetics": [style]}) is None  # nothing spent


def test_duplicate_rarities_from_a_vault_gain():
    from cardwright.core.history import duplicate_rarities
    assert duplicate_rarities(0.3) == {"uncommon": 1}
    assert duplicate_rarities(0.1) == {"common": 1}
    assert duplicate_rarities(0.4) == {"uncommon": 1, "common": 1}
    assert duplicate_rarities(0.6) == {"uncommon": 2}
    assert duplicate_rarities(0) == {} and duplicate_rarities(-1.0) == {} and duplicate_rarities(0.25) == {}


def test_a_vault_only_gain_is_a_duplicate_card():
    from cardwright.core.history import change
    rec = {"counts": {}, "owned": {}, "wildcards": {}, "boosters": {}, "gold": [1620, 1620],
           "gems": [660, 660], "vault": [33.0, 33.3]}
    e = change(rec, None, {})
    assert e["title"] == "Received 1 card" and e["duplicates"] == {"uncommon": 1}
    gold_only = change({**rec, "gold": [1595, 1620], "vault": [33.0, 33.0]}, None, {})
    assert gold_only["duplicates"] == {}


def test_a_scan_holding_two_things_becomes_two_entries():
    from cardwright.core.history import split
    pack = {"set": "EOE", "cards": [], "hidden": {}, "wildcards": {}}
    card = {"grp_id": 1, "name": "A", "set": "EOE", "delta": 1, "rarity": "rare", "owned": 1, "new": True}
    e = {"id": 7, "at": "2026-12-19T12:00:00+00:00", "trigger": "Store", "title": "Opened 1 pack · Bought 1 pack",
         "opened": [pack], "cards": [card], "packs": [{"set": "EOE", "delta": 1}], "wildcards": {"rare": 1},
         "gold": -1000, "gems": 0, "vault": 0.2, "duplicates": {}, "vault_matches": True, "vault_total": 40.0}
    parts = split(e)
    assert [p["title"] for p in parts] == ["Bought 1 pack", "Opened 1 pack", "Received 1 card"]
    bought, opened, received = parts
    assert bought["gold"] == -1000 and bought["packs"] and not bought["opened"] and not bought["cards"]
    assert opened["opened"] == [pack] and opened["wildcards"] == {"rare": 1} and opened["vault"] == 0.2 and opened["gold"] == 0
    assert received["cards"] == [card] and not received["wildcards"] and all(p["at"] == e["at"] for p in parts)
    one = {**e, "title": "Opened 1 pack", "cards": [], "packs": [], "gold": 0}
    assert split(one) == [one]  # one thing: as it was
    plus = {**e, "title": "Bought 1 pack", "opened": []}  # bought a pack, and a card came too
    assert [p["title"] for p in split(plus)] == ["Bought 1 pack", "Received 1 card"]


def test_needed_is_judged_with_the_decks_of_that_time(card_db):
    """A card put in a deck after it came does not turn gold; the judgement is kept."""
    from cardwright.logparse import LogState
    g = next(c.grp_id for c in card_db.by_id.values() if c.is_primary and int(c.rarity) == 4)
    name = card_db.canonical_name(g)
    at = datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)
    before = Deck("d", "Mine", "", {"Format": "HistoricBrawl"}, {"MainDeck": {}}, 0)
    now = replace(before, zones={"MainDeck": {g: 1}})
    log = LogState()
    log.deck_edits = [(at + timedelta(minutes=30), "d", before)]
    ws = workspace.Workspace(card_db=card_db, log=log, decks_by_id={"d": now})

    def entry():
        return {"id": 9, "at": at.isoformat(), "cards": [{"name": name, "delta": 1, "owned": 1}]}
    e = entry()
    ws._mark_needed([e])
    assert not e["cards"][0].get("needed")
    ws.log = LogState()  # the log no longer shows the edit: the kept judgement still holds
    e = entry()
    ws._mark_needed([e])
    assert not e["cards"][0].get("needed")
    e = {**entry(), "id": 10, "at": (at + timedelta(hours=1)).isoformat()}  # a copy after the edit
    ws._mark_needed([e])
    assert e["cards"][0]["needed"]


def test_a_card_put_in_a_deck_while_crafting_is_not_needed(card_db):
    """Crafted from the deck builder: the deck is saved with the card before the scan that sees
    the craft. Judged at the scan before, the deck did not want it."""
    from cardwright.logparse import LogState
    g = next(c.grp_id for c in card_db.by_id.values() if c.is_primary and int(c.rarity) == 4)
    name = card_db.canonical_name(g)
    scan = datetime(2026, 12, 21, 12, 27, 46, tzinfo=timezone.utc)
    before = Deck("d", "Mine", "", {"Format": "HistoricBrawl"}, {"MainDeck": {}}, 0)
    log = LogState()
    log.deck_edits = [(scan - timedelta(seconds=2), "d", before)]
    ws = workspace.Workspace(card_db=card_db, log=log,
                             decks_by_id={"d": replace(before, zones={"MainDeck": {g: 1}})})
    e = {"id": 102, "at": scan.isoformat(), "since": (scan - timedelta(minutes=10)).isoformat(),
         "cards": [{"name": name, "delta": 1, "owned": 1}]}
    ws._mark_needed([e])
    assert not e["cards"][0].get("needed")


def test_a_card_crafted_for_a_new_deck_is_needed(card_db):
    """A deck made after the scan before and saved with the crafted cards: they were crafted for it."""
    from cardwright.logparse import LogState
    g = next(c.grp_id for c in card_db.by_id.values() if c.is_primary and int(c.rarity) == 1)
    name = card_db.canonical_name(g)
    scan = datetime(2026, 12, 21, 14, 52, 58, tzinfo=timezone.utc)
    made = Deck("n", "New", "", {"Format": "HistoricBrawl"}, {"MainDeck": {}}, 0)
    log = LogState()
    log.deck_edits = [(scan - timedelta(minutes=7), "n", None), (scan - timedelta(minutes=6), "n", made)]
    ws = workspace.Workspace(card_db=card_db, log=log,
                             decks_by_id={"n": replace(made, zones={"MainDeck": {g: 1}})})
    e = {"id": 105, "at": scan.isoformat(), "since": (scan - timedelta(hours=1)).isoformat(),
         "cards": [{"name": name, "delta": 1, "owned": 1}]}
    ws._mark_needed([e])
    assert e["cards"][0]["needed"]
    later = {**e, "id": 106, "at": (scan + timedelta(hours=1)).isoformat(), "since": scan.isoformat()}
    ws._mark_needed([later])  # the deck was there before: as before, its later edits do not count
    assert later["cards"][0]["needed"]


def test_crafts_of_one_visit_are_one_entry():
    craft = lambda i, name, v: {"id": i, "at": f"2026-12-21T12:2{i}:00+00:00", "title": "Crafted 1 card", "visit": v,
                                "cards": [{"name": name, "delta": 1, "owned": 1}], "wildcards": {"rare": -1}}
    out = workspace._merge_crafts([craft(1, "A", "v1"), craft(2, "B", "v1"), craft(3, "C", "v2"), craft(4, "D", None)])
    assert [e["title"] for e in out] == ["Crafted 2 cards", "Crafted 1 card", "Crafted 1 card"]
    assert out[0]["wildcards"] == {"rare": -2} and [c["src"]["id"] for c in out[0]["cards"]] == [1, 2]
    assert [m["at"][14:16] for m in out[0]["merged"]] == ["21", "22"] and "merged" not in out[1]


def test_packs_opened_right_away_are_one_entry():
    def got(verb, gold, **sets):
        n = sum(sets.values())
        return {"at": "2026-12-21T12:20:00+00:00", "title": f"{verb} {n} pack{'s' if n != 1 else ''}", "gold": gold, "gems": 0,
                "packs": [{"set": s, "delta": d} for s, d in sets.items()]}
    def opened(*sets):
        return {"at": "2026-12-21T12:30:00+00:00", "title": f"Opened {len(sets)} pack{'s' if len(sets) != 1 else ''}", "gold": 0, "gems": 0,
                "opened": [{"set": s, "cards": []} for s in sets]}
    titles = lambda *es: [e["title"] for e in workspace._merge_packs(list(es))]
    out = workspace._merge_packs([got("Bought", -2000, AAA=1, BBB=1), opened("BBB", "AAA")])
    assert [(e["title"], e["gold"], len(e["packs"]), len(e["opened"])) for e in out] == [("Opened 2 packs", -2000, 2, 2)]
    assert out[0]["merged"] == [{"at": "2026-12-21T12:20:00+00:00", "title": "Bought 2 packs"},
                                {"at": "2026-12-21T12:30:00+00:00", "title": "Opened 2 packs"}]
    assert titles(got("Gained", 0, AAA=1), opened("AAA")) == ["Opened 1 pack"]
    for es in ([got("Gained", 0, AAA=1), opened("BBB")],  # another pack
               [got("Gained", 0, AAA=1), opened("AAA", "AAA")],  # more than were got
               [got("Gained", 0, AAA=2), opened("AAA")],  # fewer
               [got("Gained", 0, AAA=1), {"title": "Daily win 1"}, opened("AAA")],  # something in between
               [{**got("Gained", 0, AAA=1), "packs": [{"set": None, "delta": 1}]}, opened(None)],  # unknown set
               [{**got("Bought", -900, AAA=1), "title": "Bought 4 items", "cosmetics": [{}]}, opened("AAA")]):
        assert titles(*es) == [e["title"] for e in es]


def test_bug_report_zip(card_db):
    import io, sqlite3, zipfile
    db = workspace.store()
    db.put("jump_in_runs", {"k": {"course": "0f8b5a3e-1c2d-4e5f-8a9b-0c1d2e3f4a5b"}})
    db.put("event_messages", {"m": {"at": "t", "name": "EventClaimPrize",  # event replies kept across starts
                                    "text": '{"CourseId":"1a2b3c4d-1c2d-4e5f-8a9b-0c1d2e3f4a5b"}'}})
    ws = workspace.Workspace(card_db=card_db)
    z = zipfile.ZipFile(io.BytesIO(ws.bug_report("It broke")))
    assert "report.txt" in z.namelist() and "cardwright/cardwright.db" in z.namelist()
    assert "It broke" in z.read("report.txt").decode()
    assert not any("CardDatabase" in n or "cache" in n for n in z.namelist())
    raw = z.read("cardwright/cardwright.db")
    assert b"0f8b5a3e-1c2d" not in raw and b"jump_in_runs" in raw
    assert b"event_messages" in raw and b"EventClaimPrize" in raw and b"1a2b3c4d" not in raw  # ids replaced
    assert "Windows" not in z.read("report.txt").decode()


def test_a_pack_kind_at_zero_is_no_change():
    """Arena lists an opened pack kind at 0 for a while, then drops it (2026-12-21): the same."""
    from datetime import datetime, timezone

    from cardwright.sources.memory import MemorySnapshot
    from cardwright.workspace import fingerprint

    def scan(boosters):
        return MemorySnapshot(datetime.now(timezone.utc), None, {1: 1}, {}, 0, 0, 0.0, boosters, 0, 0, [])
    assert fingerprint(scan([{"collation_id": 100040, "count": 0}])) == fingerprint(scan([]))
    assert fingerprint(scan([{"collation_id": 100040, "count": 1}])) != fingerprint(scan([]))


def away(card_db, snap, cards, packs=1, start=6, **after):
    """The change between two scans with packs bought and opened elsewhere: `cards` are
    (set, rarity, how many), picked from cards not owned."""
    from cardwright.core.boosters import pack_set
    counts = dict(snap.counts)
    for code, rarity, n in cards:
        free = [c.grp_id for c in card_db.by_id.values()
                if pack_set(c) == code and int(c.rarity) == rarity and not counts.get(c.grp_id)]
        assert len(free) >= n
        counts.update({g: 1 for g in free[:n]})
    vault, won = after.pop("vault", 0), after.pop("won", 0)
    b = replace(snap, wc_track_position=start)
    a = replace(snap, counts=counts, wc_track_position=start + packs, vault_progress=snap.vault_progress + vault, **after)
    return change(record(b, a, card_db), card_db, {"100055": "EOE"}, won)


EOE_PACK = [("EOE", 4, 1), ("EOE", 3, 2), ("EOE", 2, 2)]  # and three commons past four: 0.3% vault


def test_a_pack_opened_elsewhere_is_told_from_its_cards(card_db, snap):
    from cardwright.core.history import split
    e = away(card_db, snap, EOE_PACK + [("DSK", 4, 1), ("DSK", 3, 1)], vault=0.3)
    opened, rest = split(e)
    assert opened["title"] == "Opened 1 pack" and [b["set"] for b in opened["opened"]] == ["EOE"]
    assert opened["opened"][0]["hidden"] == {"common": 3} and len(opened["opened"][0]["cards"]) == 5
    assert rest["title"] == "Received 2 cards" and {c["set"] for c in rest["cards"]} == {"DSK"}


def test_two_packs_opened_elsewhere(card_db, snap):
    e = away(card_db, snap, EOE_PACK + [("DSK", 4, 1), ("DSK", 3, 2), ("DSK", 2, 5)], packs=2, start=5, vault=0.3)
    assert sorted(b["set"] for b in e["opened"]) == ["DSK", "EOE"] and not e["cards"]


@pytest.mark.parametrize("cards, more", [
    (EOE_PACK, {}),  # empty slots the vault does not explain
    (EOE_PACK, {"vault": 0.6}),  # more vault than the pack's: one of its cards may be another reward
    (EOE_PACK + [("EOE", 4, 1)], {"vault": 0.3}),  # two rares of the set, and no win gave one
    (EOE_PACK + [("EOE", 4, 2)], {"vault": 0.3, "won": 1}),  # more than the wins gave
    ([("DSK", 4, 1), ("DSK", 3, 2), ("DSK", 2, 2)] + EOE_PACK, {"vault": 0.3}),  # either set fits
    (EOE_PACK[1:], {"vault": 0.3}),  # no rare: a fifth copy, which leaves no trace
    (EOE_PACK, {"vault": 0.3, "packs": 0}),  # the track did not move: no pack
])
def test_a_pack_opened_elsewhere_is_never_guessed(card_db, snap, cards, more):
    e = away(card_db, snap, cards, **more)
    assert e["opened"] == [] and e["title"].startswith("Received ")


def test_a_win_card_of_the_packs_set_goes_to_the_win(card_db, snap):
    from cardwright.core.history import split
    cards = EOE_PACK + [("EOE", 5, 1), ("DSK", 3, 1)]
    opened, rest = split(away(card_db, snap, cards, vault=0.3, won=2))
    assert [c["rarity"] for c in opened["opened"][0]["cards"]].count("mythic") == 1  # one rare or mythic
    assert rest["title"] == "Received 2 cards" and {c["set"] for c in rest["cards"]} == {"EOE", "DSK"}


def test_crafts_or_gems_in_between_leave_the_pack_unnamed(card_db, snap):
    spent = {**snap.wildcards, "rare": snap.wildcards["rare"] - 1}
    assert not away(card_db, snap, EOE_PACK, vault=0.3, wildcards=spent)["opened"]
    assert not away(card_db, snap, EOE_PACK, vault=0.3, gems=snap.gems + 20)["opened"]
    # the track gave an uncommon wildcard at 8, and it is not there: it was used
    assert not away(card_db, snap, EOE_PACK, vault=0.3, start=7)["opened"]
    got = {**snap.wildcards, "uncommon": snap.wildcards["uncommon"] + 1}
    assert away(card_db, snap, EOE_PACK, vault=0.3, start=7, wildcards=got)["track"] == {"uncommon": 1}
