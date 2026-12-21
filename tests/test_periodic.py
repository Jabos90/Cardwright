"""Daily and weekly wins from the log (History's wins panel)."""

from datetime import datetime, timezone

from cardwright.loc import Labels
from cardwright.logparse import LogState, Periodic
from cardwright.workspace import Workspace


def chests(n, key="MainNav/QuestRewards/Gold_And_XP_Reward"):
    return {str(i): {"headerLocKey": key, "locParams": {"number1": 100 * i, "number2": 25}} for i in range(1, n + 1)}


START_HOOK = {"ClientPeriodicRewards": {
    "DailyRewardSequenceId": 4, "DailyRewardResetTimestampInternal": "2026-12-19T09:00:00Z",
    "WeeklyRewardSequenceId": 15, "WeeklyRewardResetTimestampInternal": "2026-12-20T09:00:00Z",
    "DailyRewardChestDescriptions": chests(15), "WeeklyRewardChestDescriptions": chests(15, "MainNav/EventRewards/XP")}}

# after a match; a count of 0 is left out
STATUS = {"_dailyRewardResetTimestamp": "2026-12-19T09:00:00Z", "_weeklyRewardSequenceId": 3,
          "_weeklyRewardResetTimestamp": "2026-12-20T09:00:00Z",
          "_dailyRewardChestDescriptions": chests(15), "_weeklyRewardChestDescriptions": chests(15)}


def test_reads_both_shapes():
    at = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
    p = Periodic.read(START_HOOK, at)
    assert (p.daily, p.weekly, p.daily_reset) == (4, 15, "2026-12-19T09:00:00Z")
    q = Periodic.read(STATUS, at)
    assert (q.daily, q.weekly, q.weekly_reset) == (0, 3, "2026-12-20T09:00:00Z")
    assert Periodic.read({"InventoryInfo": {}}, at) is None


def workspace(payload):
    ws = Workspace()
    ws.log = LogState()
    ws.log.periodic = Periodic.read(payload, datetime(2026, 12, 18, 12, tzinfo=timezone.utc))
    ws.labels = Labels(rewards={"MainNav/QuestRewards/Gold_And_XP_Reward": "{number1} Gold\n& {number2} Mastery XP",
                                "MainNav/EventRewards/XP": "{number1} XP"})
    return ws


def test_next_reward_in_the_clients_words():
    w = workspace(START_HOOK).wins(datetime(2026, 12, 18, 13, tzinfo=timezone.utc))
    assert w["daily"] == {"wins": 4, "max": 15, "reset": "2026-12-19T09:00:00+00:00", "next": "500 Gold & 25 Mastery XP",
                          "remaining": "11,000 Gold, 275 Mastery XP",
                          "upcoming": [[n, f"{100 * n:,} Gold & 25 Mastery XP"] for n in range(5, 16)]}
    assert w["weekly"]["next"] is None  # all 15 won


def test_a_passed_reset_starts_a_new_period():
    w = workspace(START_HOOK).wins(datetime(2026, 12, 19, 10, tzinfo=timezone.utc))
    assert w["daily"]["wins"] == 0 and w["daily"]["reset"] == "2026-12-20T09:00:00+00:00"
    assert w["daily"]["next"] == "100 Gold & 25 Mastery XP"
    assert w["weekly"]["wins"] == 15  # its reset hasn't come yet
    w = workspace(START_HOOK).wins(datetime(2026, 12, 28, 10, tzinfo=timezone.utc))
    assert w["weekly"]["wins"] == 0 and w["weekly"]["reset"] == "2027-01-03T09:00:00+00:00"


def test_no_report_no_panel():
    ws = Workspace()
    ws.log = LogState()
    assert ws.wins() is None


def test_remaining_adds_up_by_kind():
    from cardwright.workspace import _sum_rewards
    assert _sum_rewards(["1 Card & 25 Mastery XP", "50 Gold & 25 Mastery XP", "1 Card", "25 Gold"]) == "75 Gold, 50 Mastery XP, 2 Cards"
    assert _sum_rewards(["1 Card"]) == "1 Card"
    assert _sum_rewards([]) is None


def test_vault_from_the_log_is_in_tenths():
    from cardwright.logparse import Inventory
    ws = Workspace()
    ws.log = LogState()
    assert ws.vault() is None
    ws.log.inventory = Inventory(seq_id=3, vault_progress=355)
    assert ws.vault() == 35.5


def test_weekly_reward_says_how_much_xp():
    from cardwright.loc import Labels
    assert Labels().reward("EPP/Level/XP", {"number1": 250}) == "250 Mastery XP"


def test_a_pet_is_named_after_its_level():
    from cardwright.loc import Labels
    lb = Labels()
    lb.cosmetics = {"MainNav/PetNames/TRK_Mastery_Companion_1": "Tribbles",
                    "MainNav/PetNames/TRK_Mastery_Companion_3": "Tribble Colony"}
    assert lb.cosmetic({"kind": "pet", "id": "TRK_Mastery_Companion.Level3"}) == "Tribble Colony"
    assert lb.cosmetic({"kind": "pet", "id": "TRK_Mastery_Companion.Level1"}) == "Tribbles"


def test_mastery_pets_first_form_uncommon_later_forms_rare():
    from cardwright.core.cosmetics import pet_rarity
    assert pet_rarity({"kind": "pet", "id": "TRK_Mastery_Companion.Level1"}) == "uncommon"
    assert pet_rarity({"kind": "pet", "id": "TRK_Mastery_Companion.Level3"}) == "rare"
    assert pet_rarity({"kind": "pet", "id": "DSK_Preorder.Level1"}) is None


def test_a_pet_shows_the_set_its_id_names(card_db):
    from cardwright.core.cosmetics import pet_set
    assert pet_set({"kind": "pet", "id": "TRK_Mastery_Companion.Level3"}, card_db) == "TRK"
    assert pet_set({"kind": "pet", "id": "Nope_Companion"}, card_db) == ""
