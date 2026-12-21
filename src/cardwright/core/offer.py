"""Rank the Jump In! packets on offer by what they can add to the collection.

A packet's cards come in two kinds: fixed cards (always in it) and random slots (one card of a
few, each with its odds). For each rarity, the chance that the packet holds at least one card of
that rarity you have no copy of is 1 - the product, over fixed cards and slots, of the chance it
does not. Packets are compared on those chances, mythic first, down to common; on a tie, the
next tier decides (cards you own one copy of, going to two), up to four, also when one copy
counts as complete: with every packet complete, more copies are still worth more than none. The best packet is the winner; two or more tied at the top share it; all equal, none.
"""

from __future__ import annotations

RARITIES = ("mythic", "rare", "uncommon", "common")


def chances(cards: list[dict], tier: int) -> dict[str, dict[str, float]]:
    """For cards owned `tier - 1` times: per rarity, the chance of at least one (`p`) and the
    expected number (`n`)."""
    out = {}
    for r in RARITIES:
        groups: dict = {}
        for c in cards:
            if c["rarity"] != r or c.get("owned") is None or c["owned"] != tier - 1:
                continue
            key = ("slot", c["slot"]) if c.get("slot") is not None else ("card", c["grp_id"], id(c))
            groups[key] = groups.get(key, 0.0) + c["pct"] / 100
        miss = 1.0
        for p in groups.values():
            miss *= 1 - min(p, 1.0)
        out[r] = {"p": 1 - miss, "n": sum(groups.values())}
    return out


def rank(packets: list[dict], target: int) -> list[dict]:
    """Each packet's chances for tiers 1..target, its sort key, and `medal`: "gold" for the one
    best packet, "silver" for packets tied at the top, None otherwise (or when all are equal)."""
    rows = []
    for p in packets:
        tiers = [chances(p["cards"], t) for t in range(1, target + 1)]
        key = tuple(round(tier[r]["p"], 9) for tier in tiers for r in RARITIES) \
            + tuple(round(tier[r]["n"], 9) for tier in tiers for r in RARITIES)
        rows.append({"key": p["key"], "tiers": tiers, "sort": key})
    if rows:
        best = max(r["sort"] for r in rows)
        top = [r for r in rows if r["sort"] == best]
        all_equal = len(top) == len(rows) and len(rows) > 1
        for r in rows:
            r["medal"] = None if all_equal or r not in top else ("gold" if len(top) == 1 else "silver")
    for r in rows:
        del r["sort"]
    return rows
