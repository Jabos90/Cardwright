"""The wildcard track: which wildcard the next packs give.

Wizards' drop-rate page: every pack adds 1 to an uncommon track and a rare/mythic track; a track
pays at 6 and starts over; the uncommon track starts at 3; the rare/mythic track pays 4 rares,
then a mythic. Arena keeps one counter, `wcTrackPosition`, 0-29, wrapping at 30. A reward comes
when the counter reaches 2, 5, 8, ... : one every 3 packs, uncommon and rare/mythic in turn.

The rewards are a fixed table, confirmed by packs (the counter before and after a
pack, and the wildcard the client showed as the track's reward; a wildcard found inside the pack
itself is not a track reward).
"""

from __future__ import annotations

CYCLE = 30
# Wildcards the track gives per pack, on average: each 30 packs, 5 uncommons, 4 rares and a mythic.
PER_PACK = {"uncommon": 5 / CYCLE, "rare": 4 / CYCLE, "mythic": 1 / CYCLE}
# place -> reward, each confirmed by packs opened 2026-12-18 to 2026-12-28: every wildcard gained
# was either in a pack or the track's. 5 paid a rare in both loops, so the table repeats.
KNOWN = {2: "uncommon", 5: "rare", 8: "uncommon", 11: "rare", 14: "uncommon", 17: "mythic",
         20: "uncommon", 23: "rare", 26: "uncommon", 29: "rare"}


MYTHIC_AT = next(p for p, r in KNOWN.items() if r == "mythic")


def kind_at(place: int) -> str:
    return KNOWN[place]


def next_reward(position: int) -> tuple[int, int]:
    """(the place of the next reward, packs to it: 1-3)."""
    q = position + 1
    while q % 3 != 2:
        q += 1
    return q % CYCLE, q - position


def summary(position: int) -> dict:
    place, packs = next_reward(position)
    after, _ = next_reward(place)
    return {"position": position, "next": kind_at(place), "packs": packs, "filled": 3 - packs,
            "then": kind_at(after), "then_packs": packs + 3,
            "mythic_packs": (MYTHIC_AT - position) % CYCLE or CYCLE}


def rewards(before: int | None, after: int | None, packs: int) -> dict[str, int] | None:
    """The wildcards the track gave while `packs` packs were opened, from the counter before and
    after: {rarity: n}. Counted from the packs, so more than a full cycle (30) is still right.
    None when the counter is unknown or the packs do not explain its move (then nothing is said)."""
    if before is None or after is None or packs <= 0 or (before + packs) % CYCLE != after:
        return None
    out: dict[str, int] = {}
    for k in range(before + 1, before + packs + 1):
        if k % 3 == 2:
            r = kind_at(k % CYCLE)
            out[r] = out.get(r, 0) + 1
    return out
