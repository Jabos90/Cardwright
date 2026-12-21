"""Removing identifiers from Arena's log text: ids, names of players and anything shaped like a
UUID. Card, art, set, booster and packet ids stay (they say nothing about the player)."""

from __future__ import annotations

import re

SECRET_KEYS = re.compile(r'"((?:\w*(?:Id|ID|id)|\w*(?:screen|player|persona|display|user|account|opponent)\w*Name'
                         r'|\w*[Nn]ame[Tt]ag|Description))"\s*:\s*("(?:[^"\\]|\\.)*"|-?\d+)', re.I)
KEEP = {"grpid", "cardid", "artid", "displayartid", "displaygrpid", "deckartid", "decktileid", "setcode",
        "collationid", "packetname"}
# a deck's own name (free text the player chose); Arena's preset names ("?=?Loc/...") stay
DECK_NAME = re.compile(r'"Name"\s*:\s*"(?!\?=\?Loc)(?:[^"\\]|\\.)*"')
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def clean(text: str) -> str:
    def repl(m: re.Match) -> str:
        key = m.group(1)
        return m.group(0) if key.lower() in KEEP else f'"{key}": "…"'
    return UUID.sub("…", DECK_NAME.sub('"Name": "…"', SECRET_KEYS.sub(repl, text)))


NAME_KEYS = re.compile(r'"(\w*(?:screen|player|persona|display|user|account|opponent)\w*Name)"\s*:\s*"((?:[^"\\]|\\.)*)"', re.I)
# ids that point at a person or their device: removed wherever they appear (other ids only in
# their own "...Id": pair, by clean())
ID_VALUES = re.compile(r'"(\w*(?:user|persona|account|player|client|session|opponent|screen|device)\w*(?:Id|ID|id))"'
                       r'\s*:\s*"((?:[^"\\]|\\.)*)"', re.I)
# an Arena account id: 26 capitals and digits
ACCOUNT_ID = re.compile(r"(?<![A-Z0-9])[A-Z0-9]{26}(?![A-Z0-9])")


def clean_log(text: str, also: tuple[str, ...] = ()) -> str:
    """A whole Player.log without identifiers, for a bug report: clean() first, then every value
    seen under a name or id key (names of players, user, client, session ids...) removed wherever
    else it appears (as a key, in free text). `also`: more words to remove (the Windows user name)."""
    secrets: set[str] = set(w for w in also if len(w) >= 3)
    for m in NAME_KEYS.finditer(text):
        if len(m.group(2)) >= 3:
            secrets.add(m.group(2))
            secrets.add(m.group(2).split("#")[0])  # the name without its #number
    for m in ID_VALUES.finditer(text):
        if m.group(1).lower() not in KEEP and len(m.group(2)) >= 8:
            secrets.add(m.group(2))
    out = ACCOUNT_ID.sub("…", clean(text))
    single = {w.lower() for w in secrets if re.fullmatch(r"[\w#]+", w)}
    if single:  # each word looked up: fast on a 75 MB log
        out = re.sub(r"[\w#]{3,}", lambda m: "…" if m.group(0).lower() in single else m.group(0), out)
    spaced = [w for w in secrets if not re.fullmatch(r"[\w#]+", w)]  # names with spaces, dots...
    if spaced:
        out = re.sub(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in sorted(spaced, key=len, reverse=True)) + r")(?!\w)",
                     "…", out, flags=re.I)
    return out
