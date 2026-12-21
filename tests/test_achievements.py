"""Achievement rewards in History: named after the achievement (made-up labels)."""

from types import SimpleNamespace

from cardwright.core import cosmetics
from cardwright.loc import Labels

LABELS = Labels(achievements={"Achievements/Core/Advanced/RareDraft": "Rare Drafter",
                              "Achievements/Core/Advanced/NoCreatures": "A Party of None",
                              "Achievements/Core/Advanced/Vault": "Vault Cracker"},
                cosmetics={"emote:Phrase_X": "Never didn't have it"})
DB = SimpleNamespace(by_id={})


def test_names():
    a = LABELS.achievement
    assert a("Achievements_Core", "RareDrafterReward") == "Rare Drafter"  # reads like the id
    assert a("Achievements_Core", "NoCreaturesWinReward") == "A Party of None"  # the id starts with the key
    assert a("Achievements_Core", "PoisonVictoryReward") == "Poison Victory"  # neither: the id, readable
    assert a("Achievements_TRK", "RareDrafterReward") == "Rare Drafter"  # another graph: not its titles


def test_an_entry_of_its_own():
    gain = {"kind": "emote", "id": "Phrase_X", "key": "emote:Phrase_X", "at": "2026-12-21T17:41:40+00:00",
            "source": "Achievement:Achievements_Core:RareDrafterReward"}
    nearby = {"id": 5, "at": "2026-12-21T17:41:50+00:00", "title": "Received 1 card", "cards": [], "packs": [], "wildcards": {}}
    entries = cosmetics.place([nearby], [gain], [], {}, DB, LABELS)
    e = next(e for e in entries if e.get("achievement"))
    assert e["title"] == "Achievement: Rare Drafter" and [c["cosmetic"] for c in e["cosmetics"]] == ["Emote"]
    assert "cosmetics" not in nearby


def test_a_better_source_replaces_the_old():
    gains = {"emote:Phrase_X": {"key": "emote:Phrase_X", "source": "AccumulativePayoutNode"}}
    cosmetics.learn({"emote:Phrase_X"}, [], gains, {"emote:Phrase_X": "Achievement:Achievements_Core:RareDrafterReward"})
    assert gains["emote:Phrase_X"]["source"] == "Achievement:Achievements_Core:RareDrafterReward"


def test_an_emote_named_under_a_shorter_key():
    labels = Labels(cosmetics={"emote:NeverDidnt": "Never didn't have it!"})
    assert labels.cosmetic({"kind": "emote", "id": "Phrase_FDN_NeverDidntHaveIt"}) == "Never didn't have it!"
