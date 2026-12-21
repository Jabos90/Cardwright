"""Draft and sealed events in History (logparse.DraftRun): the change holding an event's card
pool becomes the event's entry, its cards in the order they were picked, one row per pack (a
sealed or bot draft without logged picks: its pool). The entry fee comes from the log, so it is
shown as paid (gold, gems or a token), never guessed from the scan; prizes claimed later join
the entry (core/events.py, through `placed`)."""

from __future__ import annotations

import re
from collections import Counter

from ..carddb import CardDB
from .history import is_plain, own_entry, plain_title

_WORDS = {"Trad": "Traditional"}


def kind(event: str) -> str:
    """ "PremierDraft_DAR_20261215" -> "Premier Draft"; "TradSealed_..." -> "Traditional Sealed"."""
    words = re.findall(r"[A-Z][a-z]*|[a-z]+|\d+", event.split("_")[0])
    return " ".join(_WORDS.get(w, w) for w in words) or event


def event_set(event: str) -> str | None:
    parts = event.split("_")
    return parts[1] if len(parts) > 1 and re.fullmatch(r"[A-Z0-9]{2,5}", parts[1]) else None


def token_name(key: str) -> str:
    return " ".join(re.findall(r"[A-Z][a-z]*|\d+", key)) or key


def annotate(entry: dict, runs: list[dict], used: dict, placed: dict, card_db: CardDB, labels) -> dict | None:
    """Make the entry (or an entry of its own, when it holds something else too) the draft's, if
    the change holds the run's pool. `used`: run key -> its entry. `placed`: core/events.py's
    course -> entry, so the event's prizes join this entry."""
    gained = {c["grp_id"]: c for c in entry.get("cards", []) if c["delta"] > 0}
    best, score = None, 0
    for run in runs:
        if run["key"] in used or not run["pool"] or not run.get("completed_at") or entry["at"] < run["completed_at"]:
            continue
        want = Counter(run["pool"])
        hit = sum(min(n, gained[g]["delta"]) for g, n in want.items() if g in gained)
        if hit * 2 >= len(run["pool"]) and hit > score:  # most of the pool (copies past four go to the vault)
            best, score = run, hit
    if best is None:
        return None
    target = entry if is_plain(entry.get("title")) else own_entry(entry)
    used[best["key"]] = target
    left = {g: c["delta"] for g, c in gained.items()}
    copy_no: Counter = Counter()

    def item(g: int) -> dict:
        """One copy, numbered like copies across packs: owned 1, 2, 3... NEW on the first only."""
        c = gained.get(g)
        if c is None or left.get(g, 0) <= 0:  # past four copies: vault progress (or not in this change)
            card = card_db.by_id.get(g)
            base = c or {"grp_id": g, "name": card_db.canonical_name(g) if card else f"unknown card {g}",
                         "set": card.set_code if card else "", "rarity": "special", "owned": None, "new": False}
            return {**base, "delta": 1, "converted": 1, "new": False, "into": "vault"}
        left[g] -= 1
        copy_no[g] += 1
        if c.get("owned") is None:
            return {**c, "delta": 1}
        n = c["owned"] - c["delta"] + copy_no[g]
        return {**c, "delta": 1, "owned": n, "new": c.get("new", False) and copy_no[g] == 1}

    code = event_set(best["event"])
    if best["picks"]:
        packs: dict[int, list] = {}
        for p in best["picks"]:
            packs.setdefault(p["pack"], []).append(item(p["grp_id"]))
        groups = [{"name": f"Pack {n}", "set": code, "cards": cards} for n, cards in sorted(packs.items())]
    else:  # no picks logged (sealed, a bot draft): the pool as Arena lists it
        groups = [{"name": "Card pool", "set": code, "cards": [item(g) for g in best["pool"]]}]
    taken = Counter(c["grp_id"] for grp in groups for c in grp["cards"] if not c.get("converted"))
    rest = [{**c, "delta": c["delta"] - taken[c["grp_id"]]} for c in entry.get("cards", [])]
    entry["cards"] = [c for c in rest if c["delta"]]
    if target is not entry and is_plain(entry.get("title")):
        entry["title"] = plain_title(entry["cards"], entry.get("wildcards") or {})
    name = kind(best["event"]) + (f": {labels.set_name(code)}" if code else "")
    target["draft"] = {"name": name, "set": code, "fee": best.get("fee") or {}, "packs": groups,
                       "tokens": {token_name(k): v for k, v in ((best.get("fee") or {}).get("tokens") or {}).items()}}
    target["event"] = {"name": name, "prizes": [], "wins": best.get("wins", 0), "losses": best.get("losses", 0)}
    target["title"] = name
    placed[best["key"]] = target  # its prizes come here (events.annotate: a later prize)
    if target is entry:
        return None
    entry["cards"] = [c for c in entry["cards"] if c["delta"]]
    return target


def move_fees(entries: list[dict], runs: list[dict], used: dict) -> None:
    """The entry fee, as the log says it was paid, belongs to the draft's entry: gold or gems the
    scan saw leave in whichever change the joining fell in are moved there (a token never shows
    in a scan: it is only the log's)."""
    for run in runs:
        home, fee = used.get(run["key"]), run.get("fee") or {}
        if home is None or not (fee.get("gold") or fee.get("gems")) or not run.get("joined_at"):
            continue
        paid = next((e for e in entries if (e.get("since") or "") < run["joined_at"] <= e["at"]), None)
        for k in ("gold", "gems"):
            if fee.get(k):
                if paid is not None:
                    paid[k] = paid.get(k, 0) - fee[k]
                home[k] = home.get(k, 0) + fee[k]
