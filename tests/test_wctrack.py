"""The wildcard track: the next reward from packs."""

from cardwright.core import wctrack as t


def test_next_reward_alternates_every_three_packs():
    assert t.next_reward(4) == (5, 1)
    assert t.next_reward(5) == (8, 3)
    assert t.next_reward(29) == (2, 3)  # wraps at 30
    assert t.next_reward(0) == (2, 2)


def test_rewards_table():
    assert [t.kind_at(p) for p in (2, 5, 8, 11, 14, 17, 20, 23, 26, 29)] == \
        ["uncommon", "rare"] * 2 + ["uncommon", "mythic"] + ["uncommon", "rare"] * 2


def test_after_the_rare_at_11_a_mythic_comes_next():  # what Arena showed at 11 (2026-12-20)
    assert (t.summary(11)["next"], t.summary(11)["then"]) == ("uncommon", "mythic")


def test_after_the_rare_at_5_an_uncommon_comes_next():
    s = t.summary(5)
    assert (s["next"], s["packs"], s["filled"], s["then"], s["then_packs"]) == ("uncommon", 3, 0, "rare", 6)


def test_rewards_counted_from_the_packs():
    assert t.rewards(6, 13, 7) == {"uncommon": 1, "rare": 1}  # the session of 2026-12-20
    assert t.rewards(6, 13, 37) == {"uncommon": 6, "rare": 5, "mythic": 1}  # past a full cycle
    assert t.rewards(6, 14, 7) is None  # the packs do not explain the move: nothing is said
    assert t.rewards(None, 13, 7) is None


def test_packs_to_the_next_mythic():
    assert [t.summary(p)["mythic_packs"] for p in (16, 14, 10, 5, 0, 29, 18, 17)] == [1, 3, 7, 12, 17, 18, 29, 30]
    for p in range(t.CYCLE):  # the same distance wherever the mythic is named
        s = t.summary(p)
        if "mythic" in (s["next"], s["then"]):
            assert s["mythic_packs"] == (s["packs"] if s["next"] == "mythic" else s["then_packs"])
        else:
            assert s["mythic_packs"] > s["then_packs"]
