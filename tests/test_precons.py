"""Precon decks in History: their own entry, whether their scan held only them or more."""
from types import SimpleNamespace

from cardwright.core import precons


def _ids(card_db, *names):
    by = {}
    for c in card_db.by_id.values():
        if c.name in names and c.is_primary and not c.is_token:
            by.setdefault(c.name, c.grp_id)
    return [by[n] for n in names]


def _grant(card_db, cards):
    return {"deck_id": "d1", "name": "?=?Loc/Decks/Precon/Test", "loc_key": "Decks/Precon/Test",
            "seen_at": "2026-12-18T10:05:00+00:00", "excerpt": None,
            "zones": {"MainDeck": {str(g): n for g, n in cards.items()}}}


def _card(name, delta):
    return {"name": name, "delta": delta, "rarity": "uncommon"}


def test_first_start_learns_without_new():
    deck = SimpleNamespace(deck_id="a", is_precon=True)
    assert precons.new_precons({"a": deck}, None) == ([], {"a"})
    new, ids = precons.new_precons({"a": deck, "b": SimpleNamespace(deck_id="b", is_precon=True)}, ["a"])
    assert [d.deck_id for d in new] == ["b"] and ids == {"a", "b"}


def test_a_scan_of_its_own_becomes_the_precon(card_db):
    a, b = _ids(card_db, "Heartfire Hero", "Kona, Rescue Beastie")
    e = {"at": "2026-12-18T10:05:03+00:00", "cards": [_card("Heartfire Hero", 2), _card("Kona, Rescue Beastie", 1)],
         "gems": -2000, "gold": 0, "vault": 0, "title": "Received 3 cards"}
    out = precons.place([e], [_grant(card_db, {a: 2, b: 1})], card_db, lambda g: "Test Deck")
    assert len(out) == 1 and out[0]["title"] == "Bought 'Test Deck' Precon" and out[0]["gems"] == -2000


def test_bought_with_other_things_is_split(card_db):
    a, b = _ids(card_db, "Heartfire Hero", "Kona, Rescue Beastie")
    style = {"cosmetic": "Style", "name": "Some style"}
    e = {"at": "2026-12-18T10:04:40+00:00", "trigger": "Store",
         "cards": [_card("Heartfire Hero", 3), _card("Kona, Rescue Beastie", 1), _card("Blood Artist", 1)],
         "cosmetics": [style, style], "gems": -2000, "gold": -1000, "vault": 0.3, "packs": [], "wildcards": {},
         "title": "Bought 2 styles"}
    out = precons.place([e], [_grant(card_db, {a: 2, b: 1})], card_db, lambda g: "Test Deck")
    p = next(x for x in out if x.get("precon"))
    rest = next(x for x in out if not x.get("precon"))
    assert p["title"] == "Bought 'Test Deck' Precon" and p["gems"] == -2000 and p["vault"] == 0.3
    assert {c["name"]: c["delta"] for c in p["cards"]} == {"Heartfire Hero": 2, "Kona, Rescue Beastie": 1}
    assert {c["name"]: c["delta"] for c in rest["cards"]} == {"Heartfire Hero": 1, "Blood Artist": 1}
    assert rest["gold"] == -1000 and rest["gems"] == 0 and rest["vault"] == 0
    assert rest["title"] == "Bought 2 styles" and len(rest["cosmetics"]) == 2


def test_far_from_the_deck_is_left_alone(card_db):
    a, = _ids(card_db, "Heartfire Hero")
    e = {"at": "2026-12-18T09:00:00+00:00", "cards": [_card("Heartfire Hero", 2)], "gems": 0, "gold": 0, "title": "Received 2 cards"}
    out = precons.place([e], [_grant(card_db, {a: 2})], card_db, lambda g: "Test Deck")
    assert not out[0].get("precon")


def test_log_excerpt_from_the_store_cleaned(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from cardwright import workspace as w
    monkeypatch.setattr(w, "PRECON_LOGS", tmp_path / "precons")
    log = tmp_path / "Player.log"
    log.write_text('before\n{"fromSceneName":"Home","toSceneName":"Store"}\n'
                   '{"playerId":"ABC123","screenName":"Someone","grpId":93807}\n'
                   'id 0123abcd-0123-4567-89ab-0123456789ab\n', encoding="utf-8")
    ws = w.Workspace()
    ws.log_file = log
    name = ws._precon_excerpt(datetime(2026, 12, 18, 10, 5, tzinfo=timezone.utc))
    text = (tmp_path / "precons" / name).read_text(encoding="utf-8")
    assert text.startswith('"toSceneName":"Store"') and "before" not in text
    assert "ABC123" not in text and "Someone" not in text and "0123abcd" not in text and "93807" in text
