"""Event prizes in History: a claimed prize names its event, so the change holding its cards
becomes "Played '<event>'", and later prizes of the same event join that entry."""

from __future__ import annotations

from ..carddb import CardDB
from .history import is_plain, own_entry, plain_title


def annotate(entry: dict, claims: list[dict], used: dict[str, dict], card_db: CardDB, labels) -> list[dict]:
    """`used`: claim key -> True once placed; course id -> its entry (the first prize's). Returns new
    entries: an event's first prize found in an entry that holds something else gets its own."""
    new = []
    for claim in claims:
        if claim["key"] in used or (claim.get("at") and entry.get("at") and entry["at"] < claim["at"]):
            continue  # placed already, or claimed after this scan
        gained = {c["grp_id"]: c for c in entry.get("cards", []) if c["delta"] > 0}
        want = {}
        for g in claim["cards"]:
            want[g] = want.get(g, 0) + 1
        if not want and not claim["gold"] and not claim["gems"]:
            continue
        if any(gained.get(g, {}).get("delta", 0) < n for g, n in want.items()):
            continue  # this change does not hold the prize's cards
        if not want and entry.get("trigger") != "EventClaimPrize":
            continue  # a prize of only gold or gems: only the scan right after the claim
        used[claim["key"]] = True
        prizes = []
        for g, n in want.items():
            c = gained[g]
            prizes.append({**c, "delta": n})
        rest = []
        for c in entry.get("cards", []):
            n = want.get(c["grp_id"], 0)
            if c["delta"] - n:
                rest.append({**c, "delta": c["delta"] - n})
        gold = claim["gold"] if 0 < claim["gold"] <= entry.get("gold", 0) else 0
        gems = claim["gems"] if 0 < claim["gems"] <= entry.get("gems", 0) else 0
        won = []  # the prize's packs, as the scan counted them
        for b in claim.get("boosters") or []:
            got = next((p for p in entry.get("packs", []) if p["set"] == b["set"] and p["delta"] >= b["count"]), None)
            if got:
                got["delta"] -= b["count"]
                won.append({**got, "delta": b["count"]})
        entry["packs"] = [p for p in entry.get("packs", []) if p["delta"]]

        def add_packs(home: dict) -> None:
            for w in won:
                same = next((p for p in home.setdefault("packs", []) if p["set"] == w["set"]), None)
                if same:
                    same["delta"] += w["delta"]
                else:
                    home["packs"].append(w)
        home = used.get(claim["course"])
        if home is None:  # the event's first prize: this entry becomes the event's, or one of its own
            alone = is_plain(entry.get("title")) and not (entry.get("opened") or entry.get("packs") or entry.get("jump_in"))
            home = entry if alone else own_entry(entry)
            used[claim["course"]] = home
            entry["cards"] = rest
            home["event"] = {"name": labels.event(claim["event"]), "prizes": prizes,
                             "wins": claim["wins"], "losses": claim["losses"]}
            home["title"] = f"Played '{home['event']['name']}'"
            add_packs(home)  # back into this entry, or into the event's own
            if not alone:
                home["gold"], home["gems"] = gold, gems
                entry["gold"] = entry.get("gold", 0) - gold
                entry["gems"] = entry.get("gems", 0) - gems
                new.append(home)
            continue
        # a later prize: into the first one's entry
        add_packs(home)
        ev = home["event"]
        for p in prizes:
            same = next((x for x in ev["prizes"] if x["grp_id"] == p["grp_id"]), None)
            if same:
                same["delta"] += p["delta"]
                same["owned"] = p["owned"]
            else:
                ev["prizes"].append(p)
        ev["wins"], ev["losses"] = max(ev["wins"], claim["wins"]), max(ev["losses"], claim["losses"])
        home["gold"] = home.get("gold", 0) + gold
        home["gems"] = home.get("gems", 0) + gems
        entry["cards"] = rest
        if is_plain(entry.get("title")):
            entry["title"] = plain_title(rest, entry.get("wildcards") or {})
        entry["gold"] = entry.get("gold", 0) - gold
        entry["gems"] = entry.get("gems", 0) - gems
        if not (entry["cards"] or entry.get("opened") or entry.get("packs") or entry.get("wildcards")
                or entry.get("jump_in") or entry.get("event")):
            entry["title"] = "Currency changed"
    return new
