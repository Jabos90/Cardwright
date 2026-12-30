from cardwright.core import dailywins

RESET = "2026-12-20T09:00:00Z"


def card_entry(at, n=1, title=None):
    return {"at": at, "title": title or f"Received {n} card{'s' if n != 1 else ''}",
            "cards": [{"grp_id": 1, "delta": n}], "duplicates": {}}


def test_a_win_is_a_count_higher_than_the_last_one_that_day():
    points = {"2026-12-19T12:11:40+00:00": [4, RESET], "2026-12-19T12:11:45+00:00": [4, RESET],
              "2026-12-19T12:15:54+00:00": [5, RESET],
              "2026-12-18T20:00:00+00:00": [9, "2026-12-19T09:00:00Z"]}  # another day: not compared
    assert [n for _, n in dailywins.wins(points)] == [5]


def test_the_latest_win_since_the_previous_entry_names_it():
    found = dailywins.wins({"2026-12-19T12:00:00+00:00": [3, RESET], "2026-12-19T12:11:40+00:00": [4, RESET],
                            "2026-12-19T12:15:54+00:00": [5, RESET]})
    e = card_entry("2026-12-19T12:15:56+00:00")
    dailywins.annotate(e, found, "2026-12-19T12:11:41+00:00")
    assert e["title"] == "Daily win 5" and e["daily_win"] == 5


def test_a_win_before_the_previous_entry_or_long_before_names_nothing():
    found = dailywins.wins({"2026-12-19T12:00:00+00:00": [4, RESET], "2026-12-19T12:10:00+00:00": [5, RESET]})
    e = card_entry("2026-12-19T12:12:00+00:00")
    dailywins.annotate(e, found, "2026-12-19T12:11:00+00:00")  # the gold entry after win 5 came first
    assert e["title"] == "Received 1 card"
    late = card_entry("2026-12-19T12:30:00+00:00")
    dailywins.annotate(late, found, None)  # twenty minutes on: not the win's scan
    assert late["title"] == "Received 1 card"


def test_more_cards_than_the_win_gives_and_a_copy_past_four():
    pts = {"2026-12-19T12:00:00+00:00": [6, RESET], "2026-12-19T12:05:00+00:00": [7, RESET]}
    e = card_entry("2026-12-19T12:05:02+00:00", n=2, title="Received 2 cards")
    dailywins.annotate(e, dailywins.wins(pts), None)
    assert e["title"] == "Received 2 cards"  # which card was the win's isn't known: left as it was
    vault_only = {"at": "2026-12-19T12:05:02+00:00", "title": "Received 1 card", "cards": [], "duplicates": {"uncommon": 1}}
    dailywins.annotate(vault_only, dailywins.wins(pts), None)
    assert vault_only["title"] == "Daily win 7"


def test_other_entries_keep_their_titles():
    pts = {"2026-12-19T12:00:00+00:00": [6, RESET], "2026-12-19T12:05:00+00:00": [7, RESET]}
    crafted = {"at": "2026-12-19T12:05:02+00:00", "title": "Crafted 1 card", "cards": [{"grp_id": 1, "delta": 1}]}
    dailywins.annotate(crafted, dailywins.wins(pts), None)
    assert crafted["title"] == "Crafted 1 card"


def test_a_card_after_a_gold_win_is_not_that_win():
    """Win 2 gives gold: a card just after it (a mastery level the match finished) keeps its title."""
    found = dailywins.wins({"2026-12-20T12:00:00+00:00": [1, RESET], "2026-12-20T12:10:00+00:00": [2, RESET]})
    e = card_entry("2026-12-20T12:10:05+00:00")
    dailywins.annotate(e, found, "2026-12-20T12:01:00+00:00")
    assert e["title"] == "Received 1 card" and "daily_win" not in e


def _gold_win_found():
    return dailywins.wins({"2026-12-20T12:00:00+00:00": [1, RESET], "2026-12-20T12:10:00+00:00": [2, RESET]})


def test_a_gold_win_moves_only_its_gold_into_an_entry_of_its_own():
    e = {"at": "2026-12-20T12:10:05+00:00", "title": "Gained 1 pack", "packs": [{"set": "TRK", "delta": 1}],
         "cards": [], "gold": 500, "duplicates": {}}
    win = dailywins.annotate_gold(e, _gold_win_found(), "2026-12-20T12:01:00+00:00", {2: 100})
    assert win["title"] == "Daily win 2" and win["gold"] == 100 and win["daily_win"] == 2
    assert e["title"] == "Gained 1 pack" and e["gold"] == 400  # the rest stays where it was


def test_a_gold_only_entry_of_just_the_wins_gold_is_renamed():
    e = {"at": "2026-12-20T12:10:05+00:00", "title": "Currency changed", "cards": [], "gold": 100, "duplicates": {}}
    assert dailywins.annotate_gold(e, _gold_win_found(), None, {2: 100}) is None
    assert e["title"] == "Daily win 2" and e["gold"] == 100


def test_less_gold_than_the_win_gives_names_nothing():
    e = {"at": "2026-12-20T12:10:05+00:00", "title": "Currency changed", "cards": [], "gold": 50, "duplicates": {}}
    assert dailywins.annotate_gold(e, _gold_win_found(), None, {2: 100}) is None
    assert e["title"] == "Currency changed" and e["gold"] == 50


AWAY = {"2026-12-19T12:00:00+00:00": [9, RESET], "2026-12-19T14:00:00+00:00": [15, RESET]}  # six wins on a phone


def several(parts, points=AWAY):
    found = dailywins.wins(points)
    dailywins.annotate_several(parts, found, dailywins.spans(points), None, dailywins.CARD_WINS, {10: 50, 12: 25, 14: 25})
    return found


def test_wins_played_elsewhere_name_their_cards_and_take_their_gold():
    pack = {"at": "2026-12-19T14:00:02+00:00", "title": "Opened 1 pack", "opened": [{}], "gold": -800}
    e = card_entry("2026-12-19T14:00:02+00:00", n=3)
    assert several([pack, e]) == []
    assert e["title"] == "Daily wins 10\u201315" and e["gold"] == 100 and pack["gold"] == -900


def test_cards_the_wins_before_a_scan_gave():
    won = lambda at, since=None: dailywins.cards_won(dailywins.wins(AWAY), dailywins.spans(AWAY), at, since, dailywins.CARD_WINS)
    assert won("2026-12-19T14:00:02+00:00") == 3  # 11, 13 and 15
    assert won("2026-12-19T14:30:00+00:00") == won("2026-12-19T14:00:02+00:00", "2026-12-19T14:00:01+00:00") == 0


def test_wins_played_elsewhere_with_other_cards_name_nothing():
    for n in (1, 2, 4):  # one missing (a copy past four) or one from something else
        e = card_entry("2026-12-19T14:00:02+00:00", n=n)
        found = several([e])
        dailywins.annotate(e, found, None)
        assert e["title"].startswith("Received ") and "daily_win" not in e
    vault = {**card_entry("2026-12-19T14:00:02+00:00", n=3), "vault": 0.3}
    several([vault])
    assert vault["title"] == "Received 3 cards"


def test_two_wins_with_one_card_among_them_are_named_as_before():
    points = {"2026-12-19T12:00:00+00:00": [9, RESET], "2026-12-19T14:00:00+00:00": [11, RESET]}
    e = card_entry("2026-12-19T14:00:02+00:00")
    dailywins.annotate(e, several([e], points), None)
    assert e["title"] == "Daily win 11"
