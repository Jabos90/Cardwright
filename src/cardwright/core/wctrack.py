"""The wildcard track: which wildcard the next packs give.

Wizards' drop-rate page: every pack adds 1 to an uncommon track and a rare/mythic track; a track
pays at 6 and starts over; the uncommon track starts at 3; the rare/mythic track pays 4 rares,
then a mythic. Arena keeps one counter, `wcTrackPosition`, 0-29, wrapping at 30. A reward comes
when the counter reaches 2, 5, 8, ... : one every 3 packs, uncommon and rare/mythic in turn.

The rewards are a fixed table, filled in as packs confirm them (the counter before and after a
pack, and the wildcard the client showed as the track's reward; a wildcard found inside the pack
itself is not a track reward).
"""

from __future__ import annotations

CYCLE = 30
# Wildcards the track gives per pack, on average: each 30 packs, 5 uncommons, 4 rares and a mythic.
PER_PACK = {"uncommon": 5 / CYCLE, "rare": 4 / CYCLE, "mythic": 1 / CYCLE}
# place -> reward. Confirmed by packs: 5 (rare, 2026-12-18, 4 to 5), 8 (uncommon, 2026-12-20, 7 to
# 8), 11 (rare, 2026-12-20, 10 to 11), 17 (mythic, 2026-12-23, 16 to 17). Shown by Arena at position 11 (2026-12-20): a mythic next on
# the rare/mythic track, so 17 is the mythic (four rares, 23, 29, 5 and 11, then the mythic),
# and at 17 (2026-12-23): a rare next on that track, so 23 is a rare. 29
# (rare, 2026-12-27, 27 to 30 over three packs, each of which had its own rare or mythic). The
# uncommon places, 2 mod 6, follow from the uncommon track starting at 3.
KNOWN = {5: "rare", 8: "uncommon", 11: "rare", 17: "mythic", 23: "rare", 29: "rare"}


def kind_at(place: int) -> str:
    if place in KNOWN:
        return KNOWN[place]
    return "uncommon" if place % 6 == 2 else "rare"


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
            "then": kind_at(after), "then_packs": packs + 3}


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
