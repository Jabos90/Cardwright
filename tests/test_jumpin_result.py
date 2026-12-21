import json

from cardwright.server import jump_in_result, jump_in_steps


def course(chosen, deck, choices=()):
    return {"InternalEventName": "Jump_In_2026", "CourseId": "c1",
            "JumpStart": {"CurrentChoices": list(choices), "PacketsChosen": [{"packetName": n} for n in chosen]},
            "CourseDeck": {"MainDeck": [{"cardId": g, "quantity": q} for g, q in deck]}}


def line(*courses):
    return "<== EventGetCoursesV2(x) " + json.dumps({"Courses": [{"InternalEventName": "Other", "CourseDeck": {"MainDeck": [{"cardId": 1, "quantity": 60}]}}, *courses]})


def test_finds_the_jump_in_deck_not_another_events():
    r = jump_in_result(line(course(["A", "B"], [(5, 1), (6, 2)])))
    assert r == {"course": "c1", "chosen": ["A", "B"], "deck": {5: 1, 6: 2}}


def test_no_result_while_a_packet_is_still_to_pick():
    assert jump_in_result(line(course(["A"], [(5, 1)], choices=[{"packetName": "C"}]))) is None
    assert jump_in_result("no json PacketsChosen CourseDeck") is None


def test_steps_keep_log_order():
    text = "\n".join(['Client.SceneChange {"fromSceneName":"PacketSelect","toSceneName":"EventLanding"}',
                      line(course(["A", "B"], [(5, 1)])),
                      "matchGameRoomStateChangedEvent MatchGameRoomStateType_Playing"])
    assert [k for k, _ in jump_in_steps(text)] == ["leave", "result", "leave"]


def test_result_shown_once_per_run():
    from cardwright.server import LiveJumpIn
    live = LiveJumpIn()
    r = jump_in_result(line(course(["A", "B"], [(5, 1)])))
    live.show_result(r)
    assert live.state()["result"] == r
    live.leave()
    live.show_result(r)  # the event page logs the deck again on every visit
    assert live.state()["result"] is None
