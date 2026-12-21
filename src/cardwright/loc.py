"""Client localization (Raw_ClientLocalization_<hash>.mtga): the client's own English labels."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

GLOB = "Raw_ClientLocalization_*.mtga"
FORMAT_PREFIX = "MainNav/DeckFormat/"
SET_PREFIX = "General/Sets/"
PACKET_PREFIX = "Events/Packets/"  # Jump In! packets: "Events/Packets/SJMP_PacketName_DSK_Delirium" -> "Delirium"
EVENT_PREFIX = "Events/Event_Title_"  # "Events/Event_Title_MWM_Momir" -> "Midweek Magic: Momir"


@dataclass
class Labels:
    deck_names: dict[str, str] = field(default_factory=dict)  # "Decks/Precon/..." -> name
    formats: dict[str, str] = field(default_factory=dict)  # "HistoricBrawl" -> "Brawl"
    sets: dict[str, str] = field(default_factory=dict)  # "TRK" -> "Star Trek"
    packets: dict[str, str] = field(default_factory=dict)  # "SJMP_PacketName_DSK_Delirium" -> "Delirium"
    events: dict[str, str] = field(default_factory=dict)  # "MWM_Momir" -> "Midweek Magic: Momir"
    cosmetics: dict[str, str] = field(default_factory=dict)  # names of sleeves, avatars, pets, emotes, titles
    rewards: dict[str, str] = field(default_factory=dict)  # "MainNav/EventRewards/Card_And_XP" -> "1 Card & {number1} Mastery XP"
    achievements: dict[str, str] = field(default_factory=dict)  # "Achievements/Core/Advanced/RareDraft" -> "Rare Drafter"

    def achievement(self, graph: str, node: str) -> str:
        """An achievement's title from its reward node ("Achievements_Core", "RareDrafterReward").
        The node ids are not the client's text keys, so: the title that reads like the id
        ("Rare Drafter"), else the title whose key the id starts with ("NoCreaturesWin":
        "NoCreatures", "A Party of None"), else the id made readable."""
        base = re.sub(r"Reward$", "", node)
        words = re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", base)
        group = graph.replace("_", "/", 1) + "/"
        mine = {k: t for k, t in self.achievements.items() if k.startswith(group)}
        for t in mine.values():
            if t.lower() == words.lower():
                return t
        prefix = [(len(k.rsplit("/", 1)[-1]), t) for k, t in mine.items() if base.startswith(k.rsplit("/", 1)[-1])]
        return max(prefix)[1] if prefix else words

    def reward(self, key: str, params: dict) -> str | None:
        """A reward in the client's words, its {numberN} filled in; None if the client has no text."""
        # The weekly win's key reads "{count} XP" in the client, but its number comes as number1:
        # in the daily rewards' words, as they all are Mastery XP.
        text = "{number1} Mastery XP" if key == "EPP/Level/XP" else self.rewards.get(key)
        if not text:
            return None
        text = re.sub(r"\{(\w+)\}", lambda m: f"{params[m.group(1)]:,}" if isinstance(params.get(m.group(1)), int)
                      else str(params.get(m.group(1), m.group(0))), text)
        return re.sub(r"\s+", " ", text).strip()

    def cosmetic(self, info: dict) -> str:
        """A cosmetic's name from the client's text, else its id made readable."""
        kind, cid = info.get("kind"), str(info.get("id") or "")
        c = self.cosmetics
        if kind == "sleeve":
            name = c.get(f"MainNav/DeckBuilder/Sleeves/{cid}")
        elif kind == "avatar":
            base = re.sub(r"^Avatar_(Basic_)?", "", cid)
            name = c.get(f"MainNav/Profile/Avatars/{base}_Name") or c.get(f"MainNav/Profile/Avatars/{cid}_Name")
        elif kind == "pet":
            base = str(info.get("name") or cid.split(".")[0])
            level = re.search(r"\.Level(\d+)$", cid)  # "TRK_Mastery_Companion.Level3": the third form's own name
            name = ((level and c.get(f"MainNav/PetNames/{base}_{level.group(1)}"))
                    or c.get(f"MainNav/PetNames/{base}") or c.get(f"MainNav/PetNames/{base}_1"))
        elif kind == "title":
            key = str(info.get("loc_key") or "")
            name = c.get(key + "_RewardKey") or c.get(key)
        elif kind == "emote":
            name = c.get(f"emote:{cid}")
            if not name:  # "Phrase_FDN_NeverDidntHaveIt": its text is under "NeverDidnt", the longest key it starts with
                base = re.sub(r"^Phrase_([A-Z0-9]{2,5}_)?", "", cid)
                keys = [k for k in c if k.startswith("emote:") and len(k) > 10 and base.startswith(k[6:])]
                name = c[max(keys, key=len)] if keys else None
        else:
            name = None
        if name:
            return name
        words = re.sub(r"^(CardBack|Avatar|Phrase|Sticker|Title|Emote)_", "", cid.split(".")[0]).replace("_", " ")
        return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", words)

    def event(self, internal: str) -> str:
        """An event's title from its internal name ("MWM_Momir_20261215", "Jump_In_2024"): the
        longest leading part of the name that has a title."""
        parts = internal.split("_")
        for n in range(len(parts), 0, -1):
            title = self.events.get("_".join(parts[:n]))
            if title:
                return title
        return internal.replace("_", " ")

    def packet(self, key: str) -> str:
        return self.packets.get(key) or key.rsplit("_", 1)[-1]

    def format(self, fmt: str | None) -> str:
        return self.formats.get(fmt or "", fmt or "unknown format")

    def set_name(self, code: str) -> str:
        """Short display name: the client's own *_Short label if any, without the brand prefix."""
        name = self.sets.get(code + "_Short") or self.sets.get(code) or code
        name = re.sub(r"^Magic: The Gathering\W*", "", name)
        return name.replace("™", "").replace("®", "").strip(" |") or code


def load_labels(folder: Path) -> Labels:
    found = sorted(folder.glob(GLOB), key=lambda p: p.stat().st_mtime, reverse=True)
    if not found:
        return Labels()
    con = sqlite3.connect(f"{found[0].resolve().as_uri()}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT Key, enUS FROM Loc WHERE (Key LIKE 'Decks/%' OR Key LIKE ? OR Key LIKE ? "
                           "OR Key LIKE ? OR Key LIKE ?) AND enUS IS NOT NULL",
                           (FORMAT_PREFIX + "%", SET_PREFIX + "%", PACKET_PREFIX + "%", EVENT_PREFIX + "%")).fetchall()
        named = con.execute("SELECT Key, enUS FROM Loc WHERE (Key LIKE 'MainNav/DeckBuilder/Sleeves/%' "
                            "OR Key LIKE 'MainNav/Profile/Avatars/%\\_Name' ESCAPE '\\' OR Key LIKE 'MainNav/PetNames/%' "
                            "OR Key LIKE 'Titles/%' OR Key LIKE 'Emotes/%' OR Key LIKE 'MainNav/EventRewards/Emote\\_%' ESCAPE '\\') "
                            "AND enUS IS NOT NULL").fetchall()
        achievements = con.execute("SELECT Key, enUS FROM Loc WHERE Key LIKE 'Achievements/%' AND enUS IS NOT NULL "
                                   "AND Key NOT LIKE '%\\_desc%' ESCAPE '\\' AND Key NOT LIKE '%\\_extra%' ESCAPE '\\' "
                                   "AND Key NOT LIKE '%\\_alt%' ESCAPE '\\'").fetchall()
        rewards = con.execute("SELECT Key, enUS FROM Loc WHERE (Key LIKE 'MainNav/EventRewards/%' "
                              "OR Key LIKE 'MainNav/QuestRewards/%') AND enUS IS NOT NULL").fetchall()
    finally:
        con.close()
    labels = Labels()
    labels.rewards = dict(rewards)
    labels.achievements = dict(achievements)
    for key, text in named:
        labels.cosmetics[key] = text
        m = re.fullmatch(r"Emotes/.*/Full/(\w+)", key)  # an emote's full text
        if m:
            labels.cosmetics.setdefault(f"emote:{m.group(1)}", text)
        m = re.fullmatch(r"MainNav/EventRewards/Emote_(\w+)", key)  # "Tamiyo Hello Sticker Emote"
        if m:
            labels.cosmetics[f"emote:{m.group(1)}"] = text
    for key, text in rows:
        if key.startswith(SET_PREFIX):
            labels.sets[key.removeprefix(SET_PREFIX)] = text
        elif key.startswith(EVENT_PREFIX):
            labels.events[key.removeprefix(EVENT_PREFIX)] = text
        elif key.startswith(PACKET_PREFIX):
            labels.packets[key.removeprefix(PACKET_PREFIX)] = text
        elif key.startswith(FORMAT_PREFIX):
            labels.formats[key.removeprefix(FORMAT_PREFIX)] = text
        else:
            labels.deck_names[key] = text
    return labels
