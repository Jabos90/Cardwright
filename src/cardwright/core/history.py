"""History: what changed between consecutive stored scans (docs/plan-local-data-and-history.md)."""

from __future__ import annotations

from collections import Counter
from itertools import combinations_with_replacement

from ..carddb import CardDB
from . import wctrack
from .collations import GOLDEN, GOLDEN_CARDS
from ..sources.memory import MemorySnapshot

RARITY_NAMES = {1: "basic", 2: "common", 3: "uncommon", 4: "rare", 5: "mythic"}


def _booster_counts(s: MemorySnapshot) -> Counter:
    return Counter({str(b.get("collation_id")): b.get("count", 0) for b in s.boosters})


def baseline(s: MemorySnapshot, card_db: CardDB) -> dict:
    return {"baseline": True, "unique": len({card_db.canonical_name(g) for g in s.counts}),
            "copies": sum(s.counts.values())}


def record(prev: MemorySnapshot, cur: MemorySnapshot, card_db: CardDB) -> dict:
    """What changed between two scans, compactly: only the printings whose count changed (before
    and after), the owned totals of their card names, and the wildcard, pack and currency
    changes. History entries are made from these (change()), so their look can still change."""
    counts = {str(g): [prev.counts.get(g, 0), cur.counts.get(g, 0)]
              for g in set(prev.counts) | set(cur.counts) if prev.counts.get(g, 0) != cur.counts.get(g, 0)}
    names = {card_db.canonical_name(int(g)) for g in counts if int(g) in card_db.by_id}
    owned = {n: [0, 0] for n in names}
    for i, snap in enumerate((prev, cur)):
        for g, n in snap.counts.items():
            name = card_db.canonical_name(g) if g in card_db.by_id else None
            if name in owned:
                owned[name][i] += n
    bp, bc = _booster_counts(prev), _booster_counts(cur)
    return {
        "counts": counts, "owned": owned,
        "wildcards": {r: [prev.wildcards.get(r, 0), cur.wildcards.get(r, 0)] for r in ("common", "uncommon", "rare", "mythic")
                      if prev.wildcards.get(r, 0) != cur.wildcards.get(r, 0)},
        "boosters": {c: [bp.get(c, 0), bc.get(c, 0)] for c in set(bp) | set(bc) if bp.get(c, 0) != bc.get(c, 0)},
        "gold": [prev.gold, cur.gold], "gems": [prev.gems, cur.gems],
        "vault": [prev.vault_progress, cur.vault_progress],
        **track_of(prev, cur),
    }


def track_of(prev: MemorySnapshot, cur: MemorySnapshot) -> dict:
    """The wildcard track counter before and after, when both scans have it."""
    a, b = prev.wc_track_position, cur.wc_track_position
    return {"track": [a, b]} if a is not None and b is not None else {}


def change(rec: dict, card_db: CardDB, collations: dict[str, str], won: int = 0) -> dict:
    """One History entry from a change record: cards, wildcards, packs and currencies, plus a title.
    `won`: how many cards daily wins gave meanwhile (see unseen_packs)."""
    cards = []
    for gs, (before, after) in sorted(rec["counts"].items(), key=lambda x: int(x[0])):
        g, d = int(gs), after - before
        c = card_db.by_id.get(g)
        name = card_db.canonical_name(g) if c else f"unknown card {g}"
        b, a = rec["owned"].get(name, [before, after])
        cards.append({
            "grp_id": g, "name": name, "set": c.set_code if c else "", "delta": d,
            "rarity": RARITY_NAMES.get(int(c.rarity), "special") if c else "special",
            "owned": a, "new": b == 0 and d > 0,
        })
    order = {"mythic": 0, "rare": 1, "uncommon": 2, "common": 3, "basic": 4, "special": 5}
    cards.sort(key=lambda x: (x["delta"] < 0, order[x["rarity"]], x["name"]))

    wildcards = {r: a - b for r, (b, a) in rec["wildcards"].items() if a != b}
    packs = []
    for cid in sorted(rec["boosters"], key=lambda x: (x == "None", x)):
        b, a = rec["boosters"][cid]
        packs.append({"collation_id": None if cid == "None" else int(cid), "set": collations.get(cid), "delta": a - b})
    gold, gems = rec["gold"][1] - rec["gold"][0], rec["gems"][1] - rec["gems"][0]

    unseen, cards, spared = unseen_packs(rec, cards, packs, wildcards, card_db, won)
    packs += unseen

    # wildcards from the wildcard track are not in any pack: counted from the packs opened
    track = wctrack.rewards(*rec.get("track", (None, None)), -sum(p["delta"] for p in packs if p["delta"] < 0))
    track = {r: min(n, wildcards.get(r, 0)) for r, n in (track or {}).items() if wildcards.get(r, 0) > 0}
    in_packs = {r: n - track.get(r, 0) for r, n in wildcards.items()}
    opened_packs, other = reconstruct_packs(cards, packs, in_packs, card_db,
                                            vault=round(rec["vault"][1] - rec["vault"][0], 2))
    cards, other = cards + spared, other + spared
    # wildcards found in packs stay in the tags too (the tags add up every wildcard gained)
    gained = sum(c["delta"] for c in cards if c["delta"] > 0)
    titles = []
    n_opened = len(opened_packs)
    if n_opened:
        titles.append(f"Opened {n_opened} pack{'s' if n_opened != 1 else ''}")
    crafted = not n_opened and gained and any(d < 0 for d in wildcards.values())
    if crafted:
        titles.append(f"Crafted {gained} card{'s' if gained != 1 else ''}")
        # the spent wildcards are implied by the crafted cards' rarities
        wildcards = {r: d for r, d in wildcards.items() if d > 0}
    got = [p for p in packs if p["delta"] > 0]
    if got:
        n = sum(p["delta"] for p in got)
        verb = "Bought" if gems < 0 or gold < 0 else "Gained"
        titles.append(f"{verb} {n} pack{'s' if n != 1 else ''}")
    vault = round(rec["vault"][1] - rec["vault"][0], 2)
    duplicates = {}
    if not titles and not cards and not wildcards and vault > 0:
        # only the vault grew: cards you owned 4 of (a daily win's card, say) became vault
        # progress; the collection does not change, so which card is unknown
        duplicates = duplicate_rarities(vault)
        n = sum(duplicates.values())
        titles.append(f"Received {n} card{'s' if n != 1 else ''}")  # received, even if not which
    if not titles:
        titles.append(plain_title(cards, wildcards))
    hidden = sum(VAULT_STEP.get(r, 0) * n for b in opened_packs for r, n in b["hidden"].items())
    return {
        "vault_matches": abs(hidden - vault) < 0.05,  # the empty slots explain the vault change
        "title": " · ".join(titles),
        "opened": opened_packs,
        "cards": other,  # cards not placed in an opened pack
        "wildcards": wildcards,
        "track": track if n_opened else {},  # rarity -> the track's wildcards (only in the tags)
        "packs": got,
        "gold": gold,
        "gems": gems,
        "vault": vault,
        "duplicates": duplicates,  # rarity -> copies past four that only show as vault progress
        "vault_total": round(rec["vault"][1], 2),  # the vault after this change (tooltip)
    }


def unseen_packs(rec: dict, cards: list[dict], packs: list[dict], wildcards: dict, card_db: CardDB,
                 won: int = 0) -> tuple[list[dict], list[dict], list[dict]]:
    """Packs bought and opened between two scans, on a phone say: no scan ever counted them, but
    each moved the wildcard track by one. Their sets, as pack changes, only when exactly one
    choice of sets explains everything: every slot of every pack filled by a card of its set, a
    wildcard or a copy past four, and those copies the whole of the vault's growth. Otherwise
    (several choices, crafts or gems in between, a slot that does not add up) none.

    A daily win can give a card of a pack's set too: up to `won` cards more than the packs have
    room for are the wins'. Which of them came from the pack isn't known; either will do (user).
    Returns (the packs, the cards without those, those)."""
    nothing = ([], cards, [])
    before, after = rec.get("track", (None, None))
    if before is None or after is None or any(c["delta"] < 0 for c in cards) or any(d < 0 for d in wildcards.values()):
        return nothing
    if rec["gems"][1] > rec["gems"][0]:  # a rare past four gives gems: a slot no one can see
        return nothing
    opened = [p for p in packs if p["delta"] < 0]
    moved = (after - before) % wctrack.CYCLE
    unseen = moved + sum(p["delta"] for p in opened)
    if unseen <= 0 or any(p["set"] is None for p in opened):
        return nothing
    track = wctrack.rewards(before, after, moved) or {}
    in_packs = {r: wildcards.get(r, 0) - track.get(r, 0) for r in {*wildcards, *track}}
    if any(n < 0 for n in in_packs.values()):  # a wildcard the track gave is gone: something was crafted
        return nothing
    vault = round(rec["vault"][1] - rec["vault"][0], 2)

    from .boosters import pack_set  # here to keep the import graph flat
    codes = {pack_set(card_db.by_id[c["grp_id"]]) for c in cards if c["grp_id"] in card_db.by_id} - {None}
    # "": a pack none of whose cards show. It could be of any set, so if it fits, nothing is certain
    choices = list(combinations_with_replacement(sorted(codes | {GOLDEN, ""}), unseen)) if unseen <= 5 else []
    fits = []
    for sets in choices:
        found = [{"collation_id": None, "set": s, "delta": -n} for s, n in sorted(Counter(sets).items())]
        room = Counter({p["set"]: -p["delta"] for p in opened}) + Counter(sets)
        kept, spared = _spare(cards, room, card_db)
        if sum(c["delta"] for c in spared) > won:
            continue
        boxes, other = reconstruct_packs(kept, [{**p, "set": p["set"] or "?"} for p in packs + found], in_packs, card_db, vault=vault)
        if _explained(boxes, other, in_packs, vault):
            fits.append((found, kept, spared))
    if len(fits) != 1 or any(p["set"] == "" for p in fits[0][0]):
        return nothing
    return fits[0]


def _spare(cards: list[dict], room: Counter, card_db: CardDB) -> tuple[list[dict], list[dict]]:
    """(cards, the copies past what `room`, packs per set, can hold of their rarity)."""
    from .boosters import pack_set  # here to keep the import graph flat
    left = {(s, r): n * size for s, n in room.items() if s not in (GOLDEN, "") for r, size in PACK_SLOTS.items()}
    kept, spared = [], []
    for c in cards:
        card = card_db.by_id.get(c["grp_id"])
        key = (pack_set(card) if card else None, _slot(c["rarity"]))
        n = min(c["delta"], left.get(key, c["delta"]))
        if key in left:
            left[key] -= n
        if n == c["delta"]:
            kept.append(c)
            continue
        if n:  # copies of one card in both: the pack's come first
            owned = c["owned"] - (c["delta"] - n)
            kept.append({**c, "delta": n, "owned": owned})
        spared.append({**c, "delta": c["delta"] - n, "new": c["new"] and not n})
    return kept, spared


def _explained(boxes: list[dict], other: list[dict], wildcards: dict, vault: float) -> bool:
    """Whether these packs hold exactly what packs hold, with nothing left to doubt."""
    golden = [b for b in boxes if b["set"] == GOLDEN]
    if golden and (len(golden) != len(boxes) or any(len(b["cards"]) != GOLDEN_CARDS for b in golden)
                   or any(_slot(c["rarity"]) == "rare" for c in other)):
        return False  # beside other packs, which rares were the Golden Pack's isn't known
    used: Counter[str] = Counter()
    hidden = 0.0
    for b in boxes:
        used.update(b["wildcards"])
        hidden += sum(VAULT_STEP.get(r, 0) * n for r, n in b["hidden"].items())
        if b["set"] == GOLDEN:
            continue
        slots = Counter(_slot(c["rarity"]) for c in b["cards"])
        for r, n in b["wildcards"].items():
            slots[_slot(r)] += n
        slots.update({r: n for r, n in b["hidden"].items() if r != "rare"})
        if slots != Counter(PACK_SLOTS):
            return False
    return abs(hidden - vault) < 0.05 and used == Counter({r: n for r, n in wildcards.items() if n})


def learn_collations(rec: dict, card_db: CardDB, collations: dict[str, str]) -> dict[str, str]:
    """{collation id: set} for a pack type the log never named, learned from its opening: when
    the packs of one unknown collation id were all opened and their cards name a single set.
    Only rares and mythics, six per pack, are Golden Packs; other rares left over, or too many
    of them for the packs, mean the opening does not show what it was: nothing is learned."""
    unknown = [cid for cid, (b, a) in rec.get("boosters", {}).items()
               if a < b and cid != "None" and cid not in collations]
    if len(unknown) != 1:
        return {}
    b, a = rec["boosters"][unknown[0]]
    e = change(rec, card_db, collations)
    opened = e["opened"]
    gained = [c for c in e["cards"] + [c for p in opened for c in p["cards"]] if c["delta"] > 0]
    rares = sum(c["delta"] for c in gained if _slot(c["rarity"]) == "rare")
    if len(opened) == b - a and rares == GOLDEN_CARDS * (b - a) == sum(c["delta"] for c in gained):
        return {unknown[0]: GOLDEN}
    if any(c["delta"] > 0 and _slot(c["rarity"]) == "rare" for c in e["cards"]):
        return {}
    known = Counter(collations[cid] for cid, (b, a) in rec["boosters"].items()
                    if a < b and cid in collations for _ in range(b - a))
    found = Counter(p["set"] for p in opened) - known
    if any(sum(_slot(c["rarity"]) == "rare" for c in p["cards"]) > 2 for p in opened if p["set"] in found):
        return {}
    if len(found) == 1 and None not in found and sum(found.values()) == b - a:
        return {unknown[0]: next(iter(found))}
    return {}


def split(e: dict) -> list[dict]:
    """One History entry for each thing a change holds, never one entry for two (the user's rule):
    packs bought or gained (with the gold and gems spent), then the packs opened or the cards
    crafted, then cards received besides. The parts share the scan's time, in that order."""
    parts = (e.get("title") or "").split(" · ")
    got = [t for t in parts if t.startswith(("Bought ", "Gained "))]
    made = [t for t in parts if t.startswith(("Opened ", "Crafted "))]
    rest_cards = bool(e.get("cards")) and (bool(e.get("opened")) or not made)
    if len(got) + len(made) + rest_cards <= 1:
        return [e]
    base = {k: e[k] for k in ("id", "at", "since", "trigger", "vault_total") if k in e}
    empty = {"cards": [], "opened": [], "packs": [], "wildcards": {}, "gold": 0, "gems": 0, "vault": 0,
             "duplicates": {}, "vault_matches": True}
    out = [{**base, **empty, "title": t, "packs": e.get("packs", []), "gold": e.get("gold", 0), "gems": e.get("gems", 0)}
           for t in got]
    keep = {"wildcards": e.get("wildcards", {}), "vault": e.get("vault", 0), "duplicates": e.get("duplicates", {}),
            "vault_matches": e.get("vault_matches", True)}
    for t in made:
        if t.startswith("Opened "):
            out.append({**base, **empty, **keep, "title": t, "opened": e.get("opened", []), "track": e.get("track", {})})
        else:
            out.append({**base, **empty, **keep, "title": t, "cards": e.get("cards", [])})
        keep = {}  # wildcards and vault go with the first of these
    if rest_cards or (not made and (keep.get("wildcards") or keep.get("vault"))):
        out.append({**base, **empty, **keep, "cards": e.get("cards", []),
                    "title": plain_title(e.get("cards", []), keep.get("wildcards") or {})})
    if not out[0].get("gold") and not out[0].get("gems"):  # nothing bought: the currency with the first part
        out[0]["gold"], out[0]["gems"] = e.get("gold", 0), e.get("gems", 0)
    return out


# ---- pack reconstruction ---------------------------------------------------------------
# The client logs nothing when a pack is opened, so the cards of one scan are split into packs:
# group the new cards by the set whose packs hold them, take the number of packs of each set
# from the pack counts (or, for packs of unknown set, from the cards), then deal the cards into
# the packs slot by slot: one rare or mythic, two uncommons and five commons per pack. Slots left
# empty were copies past four, which turn into vault progress (0.1% common, 0.3% uncommon).
PACK_SLOTS = {"rare": 1, "uncommon": 2, "common": 5}
VAULT_STEP = {"common": 0.1, "uncommon": 0.3}


def duplicate_rarities(vault: float) -> dict[str, int]:
    """The copies past four a vault gain stands for: uncommons (0.3%) first, then commons
    (0.1%). Daily wins give uncommons; a gain not a multiple of 0.1% gives {}."""
    tenths = round(vault * 10)
    if tenths <= 0 or abs(vault * 10 - tenths) > 0.05:
        return {}
    out = {"uncommon": tenths // 3, "common": tenths % 3}
    return {r: n for r, n in out.items() if n}


def _slot(rarity: str) -> str:
    """The pack slot a card fills: a land (basic rarity) takes a common's place."""
    return "rare" if rarity in ("rare", "mythic") else "common" if rarity == "basic" else rarity


def plain_title(cards: list[dict], wildcards: dict) -> str:
    """The title of a change nothing else explains: "Received 2 cards" when cards were only
    gained; "Collection changed" otherwise (a case worth looking into)."""
    got = sum(c["delta"] for c in cards if c["delta"] > 0)
    if got and not any(c["delta"] < 0 for c in cards):
        return f"Received {got} card{'s' if got != 1 else ''}"
    return "Collection changed" if cards or wildcards else "Currency changed"


_EMPTY = {"cards": [], "opened": [], "packs": [], "wildcards": {}, "gold": 0, "gems": 0, "vault": 0, "duplicates": {}}


def own_entry(entry: dict) -> dict:
    """A new entry at the same scan, for a second thing found in it (never one entry for two)."""
    return {**{k: entry[k] for k in ("id", "at", "since", "trigger", "vault_total") if k in entry}, **_EMPTY}


GENERIC = ("Collection changed", "Currency changed")


def merged(*entries: dict) -> list[dict]:
    """The entries one History entry was made from, each with its own time and title (shown when
    hovering the time)."""
    return [m for e in entries for m in e.get("merged") or [{"at": e["at"], "title": e["title"]}]]


def is_plain(title: str | None) -> bool:
    return title is None or title in GENERIC or title.startswith("Received ")


def reconstruct_packs(cards: list[dict], packs: list[dict], wildcards: dict, card_db: CardDB,
                      vault: float | None = None) -> tuple[list[dict], list[dict]]:
    """(packs, other cards). Each pack: {"set", "cards", "hidden": {rarity: n}, "wildcards": {...}}.

    A slot is "hidden" (its card was a copy past four, turned into vault progress) only when
    the vault grew: with `vault` 0, every pack is taken as fully seen."""
    opened_known: Counter[str] = Counter()
    unknown = 0
    for p in packs:
        if p["delta"] < 0:
            if p["set"]:
                opened_known[p["set"]] += -p["delta"]
            else:
                unknown += -p["delta"]
    if not opened_known and not unknown:
        return [], cards
    golden = opened_known.pop(GOLDEN, 0)

    from .boosters import pack_set  # here to keep the import graph flat
    by_set: dict[str, list[dict]] = {}
    other = []
    for c in cards:
        card = card_db.by_id.get(c["grp_id"])
        code = pack_set(card) if card else None
        if code is None and card and card.set_code in opened_known:
            code = card.set_code  # e.g. a showcase printing or a land of an opened set
        if c["delta"] > 0 and code and c["rarity"] in ("basic", "common", "uncommon", "rare", "mythic"):
            by_set.setdefault(code, []).append(c)
        else:
            other.append(c)

    counts: dict[str | None, int] = dict(opened_known)
    # packs of unknown set: the set with the most cards not explained by known packs first
    def needed(code: str) -> int:
        k = Counter(_slot(c["rarity"]) for c in by_set[code] for _ in range(c["delta"]))
        return max(1, k["rare"], -(-k["uncommon"] // 2), -(-k["common"] // 5))
    for code in sorted((c for c in by_set if c not in counts), key=lambda c: -len(by_set[c])):
        if unknown <= 0:
            break
        counts[code] = min(unknown, needed(code))
        unknown -= counts[code]
    if unknown > 0:
        counts[None] = unknown
    for code in list(by_set):
        if code not in counts:  # cards of a set no pack was opened of: rewards, crafts
            other.extend(by_set.pop(code))
    golden_cards, other = _golden_cards(golden, counts, by_set, other)

    # copies of one card spread over several packs are numbered in pack order: the first is
    # copy 1 (NEW if none were owned), the next copy 2, ... ("owned" is the count after the change)
    gained: Counter[str] = Counter()
    for c in cards:
        if c["delta"] > 0 and c.get("owned") is not None:
            gained[c["name"]] += c["delta"]
    seen: Counter[str] = Counter()

    def numbered(c: dict) -> dict:
        if c.get("owned") is None:
            return {**c, "delta": 1}
        seen[c["name"]] += 1
        n = c["owned"] - gained[c["name"]] + seen[c["name"]]
        return {**c, "delta": 1, "owned": n, "new": n == 1}

    result = []
    wc_left = {r: n for r, n in wildcards.items() if n > 0}
    for code, n in sorted(counts.items(), key=lambda x: (x[0] is None, x[0] or "")):
        boxes = [{"set": code, "cards": [], "hidden": {}, "wildcards": {}} for _ in range(n)]
        copies = [c for c in by_set.get(code, []) for _ in range(c["delta"])]
        order = {"mythic": 0, "rare": 1, "uncommon": 2, "common": 3, "basic": 4}
        copies.sort(key=lambda c: (order[c["rarity"]], c["name"]))
        for slot in ("rare", "uncommon", "common"):
            mine = [c for c in copies if _slot(c["rarity"]) == slot]
            # deal one per pack in turn, so the guaranteed slots are filled first
            for i, c in enumerate(mine):
                boxes[i % n]["cards"].append(c)
        for b in boxes:  # number the copies in pack order (cards stay in slot order in a pack)
            b["cards"] = [numbered(c) for c in b["cards"]]
        for b in boxes:
            k = Counter(_slot(c["rarity"]) for c in b["cards"])
            # a higher rarity can stand in a lower slot (e.g. a third uncommon in a common slot)
            for hi, lo in (("rare", "uncommon"), ("uncommon", "common")):
                extra = k[hi] - PACK_SLOTS[hi]
                if extra > 0:
                    k[hi] -= extra
                    k[lo] += extra
            for slot, size in PACK_SLOTS.items():
                missing = size - k[slot]
                if missing <= 0:
                    continue
                # a wildcard can take a card's place
                for r in (("rare", "mythic") if slot == "rare" else (slot,)):
                    while missing and wc_left.get(r):
                        b["wildcards"][r] = b["wildcards"].get(r, 0) + 1
                        wc_left[r] -= 1
                        missing -= 1
                if missing and (vault is None or vault > 0):
                    b["hidden"][slot] = missing
        result.extend(boxes)
    for i in range(golden):
        mine = [numbered(c) for c in golden_cards[i::golden]]
        result.append({"set": GOLDEN, "cards": mine, "hidden": {}, "wildcards": {}})
    return result, other


def _golden_cards(packs: int, counts: dict, by_set: dict[str, list[dict]], other: list[dict]) -> tuple[list[dict], list[dict]]:
    """(the copies in `packs` Golden Packs, the other cards left): rares and mythics of sets no
    pack was opened of, then those past one per pack of an opened set (taken out of `by_set`)."""
    taken: list[dict] = []

    def take(cards: list[dict], keep: int) -> list[dict]:
        left = []
        for c in cards:
            n = 0
            if c["delta"] > 0 and _slot(c["rarity"]) == "rare":
                stay = min(keep, c["delta"])
                keep -= stay
                n = min(c["delta"] - stay, packs * GOLDEN_CARDS - len(taken))
                taken.extend([c] * n)
            if c["delta"] != n:
                left.append({**c, "delta": c["delta"] - n} if n else c)
        return left

    if packs:
        other = take(other, 0)
        for code in by_set:
            by_set[code] = take(by_set[code], counts[code])
    order = {"mythic": 0, "rare": 1}
    return sorted(taken, key=lambda c: (order[c["rarity"]], c["name"])), other
