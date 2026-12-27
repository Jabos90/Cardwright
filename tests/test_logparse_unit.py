"""Edge cases of the log parser on small synthetic logs."""

import json

import pytest

from cardwright.logparse import LogParseError, parse_log

TS = b"[UnityCrossThreadLogger]12/15/2026 4:05:06 PM\r\n"


def resp(name: str, payload: dict | str, rid: str = "00000000-0000-0000-0000-000000000000") -> list[bytes]:
    body = payload if isinstance(payload, str) else json.dumps(payload)
    return [TS, f"<== {name}({rid})\r\n".encode(), body.encode() + b"\r\n"]


def req(name: str, request: dict, rid: str = "r1", as_string: bool = True) -> list[bytes]:
    body = {"id": rid, "request": json.dumps(request) if as_string else request}
    return [TS, f"[UnityCrossThreadLogger]==> {name} {json.dumps(body)}\r\n".encode()]


def upsert(action: str, did: str, name: str, main: list[dict], rid: str = "r1") -> list[bytes]:
    request = {"ActionType": action,
               "Summary": {"DeckId": did, "Name": name, "Attributes": [{"name": "Format", "value": "HistoricBrawl"}]},
               "Deck": {"MainDeck": main, "CommandZone": [{"cardId": 2, "quantity": 1}]}}
    return req("DeckUpsertDeckV3", request, rid) + resp("DeckUpsertDeckV3", {"DeckId": did, "Name": name}, rid)


def summary(did: str, fmt: str = "HistoricBrawl", name: str = "D") -> dict:
    return {"DeckIdInternal": did, "Name": name, "Description": "",
            "Attributes": [{"name": "Format", "value": fmt}]}


def inv(seq: int, **kw) -> dict:
    return {"InventoryInfo": {"SeqId": seq, "Gold": 0, "Gems": 0, **kw}}


def test_start_hook_and_upsert_with_string_request():
    lines = resp("StartHook", {
        "DeckSummaries": [summary("a")],
        "DecksInternal": {"a": {"MainDeck": [{"cardId": 1, "quantity": 1}],
                                "CommandZone": [{"cardId": 2, "quantity": 1}]}},
    }) + upsert("Updated", "a", "D2", [{"cardId": 3, "quantity": 1}, {"cardId": 3, "quantity": 1}])
    st = parse_log(lines)
    d = st.decks["a"]
    assert d.name == "D2" and d.format == "HistoricBrawl"
    assert d.zones["MainDeck"] == {3: 2} and d.zones["CommandZone"] == {2: 1}
    assert d.zones["Sideboard"] == {}


def test_summaries_only_keep_known_contents_and_drop_deleted_decks():
    full = {"DeckSummaries": [summary("a"), summary("b")],
            "DecksInternal": {"a": {"MainDeck": [{"cardId": 1, "quantity": 4}]},
                              "b": {"MainDeck": [{"cardId": 5, "quantity": 1}]}}}
    later = {"DeckSummaries": [summary("a", name="renamed")]}
    st = parse_log(resp("StartHook", full) + resp("StartHook", later))
    assert set(st.decks) == {"a"}
    assert st.decks["a"].name == "renamed" and st.decks["a"].zones["MainDeck"] == {1: 4}


def test_new_deck_without_contents_is_marked_unknown():
    st = parse_log(resp("StartHook", {"DeckSummaries": [summary("n")]}))
    assert st.decks["n"].zones is None


def test_unknown_upsert_action_is_reported():
    st = parse_log(upsert("Mystery", "a", "D", []))
    assert st.warnings and "Mystery" in st.warnings[0]


def test_cloned_deck_is_added_beside_the_original():
    st = parse_log(upsert("CreatedNew", "a", "D", [{"cardId": 7, "quantity": 1}], "r1")
                   + upsert("Cloned", "b", "D copy", [{"cardId": 7, "quantity": 1}], "r2")
                   + upsert("Updated", "b", "D two", [{"cardId": 8, "quantity": 1}], "r3"))
    assert st.warnings == [] and set(st.decks) == {"a", "b"}
    assert st.decks["a"].name == "D" and st.decks["a"].zones["MainDeck"] == {7: 1}
    assert st.decks["b"].name == "D two" and st.decks["b"].zones["MainDeck"] == {8: 1}


def test_imported_deck_is_added():
    st = parse_log(upsert("Imported", "i", "Imported Deck", [{"cardId": 7, "quantity": 4}]))
    assert st.warnings == [] and st.decks["i"].zones["MainDeck"] == {7: 4}


def test_create_then_delete():
    lines = (upsert("CreatedNew", "n", "CW test", [{"cardId": 7, "quantity": 1}], "r1")
             + req("DeckDeleteDeck", {"DeckId": "n"}, "r2") + resp("DeckDeleteDeck", "Success", "r2"))
    st = parse_log(lines[:6])
    assert st.decks["n"].name == "CW test" and st.decks["n"].zones["MainDeck"] == {7: 1}
    st = parse_log(lines)
    assert "n" not in st.decks and st.warnings == [] and st.pending_deck_requests == {}


def test_failed_delete_keeps_deck():
    lines = (upsert("CreatedNew", "n", "D", [], "r1")
             + req("DeckDeleteDeck", {"DeckId": "n"}, "r2") + resp("DeckDeleteDeck", "Error", "r2"))
    st = parse_log(lines)
    assert "n" in st.decks and "not confirmed" in st.warnings[0]


def test_save_without_response_stays_pending():
    lines = upsert("CreatedNew", "n", "D", [], "r1")[:2]  # request only, log ends
    st = parse_log(lines)
    assert "n" not in st.decks and list(st.pending_deck_requests) == ["r1"]


def test_timestamps_are_utc():
    st = parse_log(resp("EventJoin", inv(1, Changes=[{"Source": "S", "SourceId": "x",
                                                     "GrantedCards": [{"GrpId": 1}]}])))
    assert st.card_gains[0].timestamp.utcoffset().total_seconds() == 0


def test_missing_wildcard_keys_are_zero_and_track_key_spellings():
    st = parse_log(resp("StartHook", inv(1, WildCardCommons=5, WcTrackPosition=3)))
    assert st.inventory.wildcards == {"common": 5, "uncommon": 0, "rare": 0, "mythic": 0}
    assert st.inventory.wc_track_position == 3
    st = parse_log(resp("EventJoin", inv(2, wcTrackPosition=4)))
    assert st.inventory.wc_track_position == 4


def test_gains_dedup_only_identical_changes():
    fee = {"Source": "EventPayEntry", "SourceId": "c", "GrantedCards": []}
    prize = {"Source": "EventReward", "SourceId": "c",
             "GrantedCards": [{"GrpId": 9, "CardAdded": True, "SetCode": "WOE"}],
             "ArtStyles": [{"Type": "ArtStyle", "Id": "1.DA", "ArtId": 1, "Variant": "DA"}]}
    lines = (resp("EventJoin", inv(4, Changes=[fee]))
             + resp("EventClaimPrize", inv(4, Changes=[prize]))
             + resp("EventClaimPrize", inv(4, Changes=[prize])))  # logged twice
    st = parse_log(lines)
    assert [(g.grp_id, g.set_code) for g in st.card_gains] == [(9, "WOE")]
    assert [(s.style_id, s.variant) for s in st.style_gains] == [("1.DA", "DA")]
    assert st.card_gains[0].timestamp.hour == 16


def test_uninteresting_responses_are_not_parsed():
    lines = [b"<== GraphGetGraphState(x)\r\n", b"{not json\r\n"]
    assert parse_log(lines).inventory is None


def test_bad_json_in_a_needed_message_fails_loudly():
    with pytest.raises(LogParseError):
        parse_log([b"<== StartHook(x)\r\n", b'{"InventoryInfo": \r\n'])


def test_collations_from_any_boosters_list():
    """A pack's set is learned from any Boosters list, such as a claimed reward's changes."""
    payload = {"Changes": [{"Source": "CampaignGraphTieredRewardNode", "Boosters": [{"CollationId": 100063, "SetCode": "FRA", "Count": 1}]}],
               "Boosters": [{"CollationId": 100027, "SetCode": "NEO"}]}
    st = parse_log(resp("ClaimReward", payload))
    assert st.collations == {"100063": "FRA", "100027": "NEO"}


def test_clean_removes_ids_and_names():
    from cardwright.redact import clean
    text = ('{"CourseId":"0a1b2c3d-1111-2222-3333-444455556666","screenName":"Someone#123","Name":"My deck",'
            '"InternalEventName":"MWM_Momir_20261215","GrpId":100493,"Name2":"x","DeckName":"?=?Loc/Decks/Precon/A"}')
    out = clean(text)
    assert "Someone" not in out and "My deck" not in out and "0a1b2c3d" not in out
    assert '"InternalEventName":"MWM_Momir_20261215"' in out and '"GrpId":100493' in out


def test_deck_styles_read_and_kept():
    from cardwright.logparse import Deck, _skins
    from cardwright.store import deck_from_json, deck_to_json
    skins = _skins({"CardSkins": [{"GrpId": 94936, "CCV": "FF"}, {"GrpId": 1, "CCV": ""}]})
    assert skins == {94936: "FF"}
    d = Deck("d", "n", "", {}, {"MainDeck": {94936: 1}}, 1, skins)
    assert deck_from_json(deck_to_json(d)).skins == {94936: "FF"}


def test_a_line_arena_is_still_writing_is_left_for_later(tmp_path):
    """Read while Arena writes a long reply: its first half is not parsed (and fails), it waits."""
    from cardwright.logparse import parse_files
    body = json.dumps({"InventoryInfo": {"SeqId": 3, "Gold": 100, "Gems": 5, "WildCardCommons": 1}})
    whole = f"[UnityCrossThreadLogger]12/15/2026 10:00:00 AM\r\n<== StartHook(abc)\r\n{body}\r\n"
    log = tmp_path / "Player.log"
    log.write_text(whole[: -len(body) // 2 - 2], encoding="utf-8", newline="")
    assert parse_files(log).inventory is None
    log.write_text(whole, encoding="utf-8", newline="")
    assert parse_files(log).inventory.gold == 100


def draft_log() -> list[bytes]:
    """A made-up two-pick player draft, as Arena logs one (2026-12-21): the join with its fee, each
    pack offered (Draft.Notify), each pick, then the pool when the draft is complete."""
    course = {"CourseId": "c1", "InternalEventName": "PremierDraft_DAR_20261215", "CardPool": [], "CurrentModule": "PlayerDraft"}
    fee = {"Source": "EventPayEntry", "InventoryCustomTokens": {"DraftToken": -1}, "InventoryGems": 0}
    lines = resp("EventJoin", {"Course": course, "InventoryInfo": {"SeqId": 5, "Gold": 0, "Gems": 0, "Changes": [fee]}})
    for pick, (offered, taken) in enumerate((([11, 12, 13], 12), ([21, 22], 21)), 1):
        # as in Arena's log: the pack offered right after the last pick's reply, no timestamp between
        lines += [f"[UnityCrossThreadLogger]Draft.Notify {json.dumps({'draftId': 'd1', 'SelfPick': pick, 'SelfPack': 1, 'PackCards': ','.join(map(str, offered))})}\r\n".encode()]
        lines += req("EventPlayerDraftMakePick", {"DraftId": "d1", "GrpIds": [taken], "Pack": 1, "Pick": pick})
        lines += resp("EventPlayerDraftMakePick", {"IsPickSuccessful": True})
    return lines + resp("DraftCompleteDraft", {**course, "CardPool": [12, 21], "CurrentModule": "DeckSelect"})


def test_a_draft_is_read_pick_by_pick():
    st = parse_log(draft_log())
    run = st.drafts["c1"]
    assert run.event == "PremierDraft_DAR_20261215" and run.fee == {"tokens": {"DraftToken": -1}}
    assert [(p["pick"], p["grp_id"], p["offered"]) for p in run.picks] == [(1, 12, [11, 12, 13]), (2, 21, [21, 22])]
    assert [p["ok"] for p in run.picks] == [True, True]  # Arena's answer to each pick
    assert run.pool == [12, 21] and run.completed_at


def test_a_bug_report_keeps_the_draft():
    from cardwright.logparse import excerpt
    lines = draft_log()
    assert parse_log(list(excerpt(lines))).drafts["c1"].as_dict() == parse_log(lines).drafts["c1"].as_dict()


def test_a_failed_pick_is_marked():
    lines = draft_log()
    i = lines.index(b'{"IsPickSuccessful": true}\r\n')
    lines[i] = b'{"IsPickSuccessful": false}\r\n'
    assert [p["ok"] for p in parse_log(lines).drafts["c1"].picks] == [False, True]


def test_a_bug_report_keeps_the_pick_answers():
    from cardwright.logparse import excerpt
    kept = b"".join(excerpt(draft_log()))
    assert kept.count(b'"IsPickSuccessful"') == 2


def test_an_achievement_reward_names_its_achievement():
    """Claiming an achievement's reward (2026-12-21): the request names the reward node; the
    reply lists the emote by its id alone."""
    change = {"Source": "AccumulativePayoutNode", "Emotes": ["Phrase_X"]}
    claim = req("GraphProcessV2", {"GraphId": "Achievements_Core", "NodeIds": ["RareDrafterReward"], "Payload": None})
    st = parse_log(claim + resp("GraphProcessV2", inv(1, Changes=[change])))
    assert st.cosmetic_sources == {"emote:Phrase_X": "Achievement:Achievements_Core:RareDrafterReward"}
    assert parse_log(resp("GraphProcessV2", inv(1, Changes=[change]))).cosmetic_sources == {"emote:Phrase_X": "AccumulativePayoutNode"}
