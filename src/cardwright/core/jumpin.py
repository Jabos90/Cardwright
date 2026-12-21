"""Jump In! runs in History: which packets were chosen and what each one gave.

A run (logparse.JumpInRun, kept in the database) knows the two packets and the 40-card pool,
but not which card came from which packet; packets of different sets are told apart by the
cards' set. The collection change between two scans tells which copies were really added: a
copy past four is not, it became vault progress (common, uncommon) or gems (rare, mythic).
"""

from __future__ import annotations

import re
from collections import Counter

from ..carddb import CardDB
from .history import RARITY_NAMES, is_plain, own_entry, plain_title

_SET = re.compile(r"^(?:SJMP_PacketName_)?([A-Z0-9]{2,5})_")


def packet_set(key: str) -> str | None:
    m = _SET.match(key)
    return m.group(1) if m else None


BASICS = {"Plains", "Island", "Swamp", "Mountain", "Forest", "Wastes"}


def _is_basic(card) -> bool:
    return card is not None and int(card.rarity) == 1  # Arena's "land" rarity: basics and Jump In! lands


def _is_basic_land(card_db: CardDB, g: int) -> bool:
    name = card_db.canonical_name(g)
    return name in BASICS or name.removeprefix("Snow-Covered ") in BASICS


def annotate(entry: dict, runs: list[dict], used: dict[str, dict], card_db: CardDB, labels) -> dict | None:
    """Turn the cards of a run into entry["jump_in"], if the change holds them. `used`: run key ->
    its entry, so a prize claimed after a later scan is moved into the run's own entry (the claim
    reply names the event and the card together, so the prize is certain); an entry left with
    nothing is marked "drop"."""
    gained = {c["grp_id"]: c for c in entry.get("cards", []) if c["delta"] > 0}
    for run in runs:
        home = used.get(run["key"])
        if home is None or not run["prize"] or home["jump_in"]["prize"] or not set(run["prize"]) <= gained.keys():
            continue
        for g, n in Counter(run["prize"]).items():
            c = gained[g]
            home["jump_in"]["prize"].append({**c, "delta": n, "converted": max(0, n - c["delta"]), "into":
                                             "vault" if c["rarity"] in ("common", "uncommon") else "gems"})
        entry["cards"] = [c if c["grp_id"] not in run["prize"] else {**c, "delta": c["delta"] - run["prize"].count(c["grp_id"])}
                          for c in entry["cards"]]
        entry["cards"] = [c for c in entry["cards"] if c["delta"]]
        if is_plain(entry.get("title")):
            entry["title"] = plain_title(entry["cards"], entry.get("wildcards") or {})
        if not (entry["cards"] or entry.get("opened") or entry.get("packs") or entry.get("wildcards")):
            if entry.get("gold") or entry.get("gems") or entry.get("vault"):
                entry["title"] = "Currency changed"
            else:
                entry["drop"] = True
        gained = {c["grp_id"]: c for c in entry["cards"] if c["delta"] > 0}
    best, score = None, 0
    for run in runs:
        if run["key"] in used or not run["pool"]:
            continue
        ids = {g for g in run["pool"] + run["prize"] if not _is_basic(card_db.by_id.get(g))}
        hit = len(ids & gained.keys())
        if hit > score:
            best, score = run, hit
    if best is None:
        return None
    target = entry if is_plain(entry.get("title")) else own_entry(entry)  # the entry holds something else too: an entry of its own
    used[best["key"]] = target
    left = {g: c["delta"] for g, c in gained.items()}

    def item(g: int, copies: int) -> dict:
        card = card_db.by_id.get(g)
        base = gained.get(g) or {
            "grp_id": g, "name": card_db.canonical_name(g) if card else f"unknown card {g}",
            "set": card.set_code if card else "", "new": False, "owned": None,
            "rarity": RARITY_NAMES.get(int(card.rarity), "special") if card else "special"}
        added = min(copies, left.get(g, 0))
        if added:
            left[g] -= added
        rarity = base["rarity"]
        return {**base, "delta": copies, "converted": copies - added,
                "into": "vault" if rarity in ("common", "uncommon") else "gems"}

    sets = [packet_set(p["packet"]) for p in best["chosen"]]
    split = len(best["chosen"]) == 2 and sets[0] and sets[1] and sets[0] != sets[1]
    groups = [{"name": labels.packet(p["packet"]), "colors": p["colors"], "cover": p["cover"],
               "set": s, "cards": []} for p, s in zip(best["chosen"], sets)]
    if not split and groups:
        groups = [{"name": " + ".join(g["name"] for g in groups), "colors": "".join(dict.fromkeys(
            "".join(g["colors"] for g in groups))), "cover": groups[0]["cover"], "set": sets[0], "cards": []}]
    lands = []
    extra = []
    for g, n in Counter(best["pool"]).items():
        card = card_db.by_id.get(g)
        if _is_basic_land(card_db, g):
            continue  # basic lands: always there, not worth a line
        if _is_basic(card):
            # a Jump In! land: in the packet of exactly its colours, if just one has them
            land = {**item(g, n), "converted": 0, "owned": None}
            match = [x for x in groups if card and card.color_identity and set(x["colors"]) == set(card.color_identity)]
            home_list = match[0]["cards"] if len(match) == 1 else lands
            same = next((c for c in home_list if c["name"] == land["name"]), None)  # other printings
            if same:
                same["delta"] += land["delta"]
            else:
                home_list.append(land)
            continue
        home = next((x for x in groups if card and x["set"] == card.set_code), None)
        (home["cards"] if home else extra).append(item(g, n))
    order = {"mythic": 0, "rare": 1, "uncommon": 2, "common": 3, "basic": 4, "special": 5}
    for x in groups:
        x["cards"].sort(key=lambda c: (order[c["rarity"]], c["name"]))
    extra.sort(key=lambda c: (order[c["rarity"]], c["name"]))
    # the prize, when the same change holds it (no scan between the picks and the claim)
    prize = [item(g, n) for g, n in Counter(best["prize"]).items() if left.get(g, 0) > 0]

    entry["cards"] = [{**c, "delta": left[c["grp_id"]]} if c["grp_id"] in left else c
                      for c in entry.get("cards", []) if c["grp_id"] not in left or left[c["grp_id"]] > 0]
    if target is not entry and not (entry["cards"] or entry.get("opened") or entry.get("packs") or entry.get("wildcards")):
        entry["drop"] = True
    split_off, entry = target is not entry, target
    entry["jump_in"] = {"packets": groups, "extra": extra, "lands": sorted(lands, key=lambda c: c["name"]), "prize": prize,
                        "wins": best["wins"], "losses": best["losses"]}
    title = f"Played '{labels.event(best.get('event') or 'Jump_In')}'"
    entry["title"] = title
    return entry if split_off else None
