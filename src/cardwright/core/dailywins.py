"""Daily wins in History (docs/plan-daily-wins-in-history.md): after every match Arena reports the
daily win count, and Cardwright scans right then, so a change taken just after a count went up
holds that win's reward. A card win's entry is named after it: "Daily win 7"."""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from datetime import datetime, timedelta

from .history import is_plain, merged, own_entry

# The wins whose reward holds a card (Arena's daily track; the log's own descriptions, when it has
# them, take precedence): a card that comes with any other win came from something else, such as a
# mastery level the match finished.
CARD_WINS = frozenset({5, 7, 9, 11, 13, 15})
WITHIN = timedelta(minutes=5)  # the scan follows the status at once; later than this, it was missed then


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def wins(points: dict[str, list]) -> list[tuple[datetime, int]]:
    """(time, win number) of every status that reported a higher daily count than the status
    before it in the same day (same reset time). `points`: time ISO -> [daily count, reset ISO]."""
    out, last = [], {}
    for at in sorted(points, key=_t):
        n, reset = points[at]
        before = last.get(reset)
        if before is not None and n > before:
            out.append((_t(at), n))
        last[reset] = n
    return out


def spans(points: dict[str, list]) -> dict[datetime, int]:
    """The wins one status reported at once: {time: the first of them}, for wins()'s times. More than
    one means they were played where Cardwright saw nothing, on a phone say."""
    out, last = {}, {}
    for at in sorted(points, key=_t):
        n, reset = points[at]
        if last.get(reset) is not None and n > last[reset]:
            out[_t(at)] = last[reset] + 1
        last[reset] = n
    return out


def _since(found: list[tuple[datetime, int]], at: str, since: str | None, gems: int = 0) -> list[int]:
    """Where in `found` the wins are that a scan's change holds: all reported since the change
    before it, however late the scan is (Cardwright was closed, say). A win always gives its
    reward, so the cards can be counted against the wins. Not when a late scan also gained gems:
    a rare past four becomes gems, so a win's card may be among them. Without a change before
    (`since`), only wins just before the scan."""
    t1, after = _t(at), _t(since) if since else None
    hits = [i for i, (t, _) in enumerate(found) if t <= t1 and (t > after if after else t1 <= t + WITHIN)]
    if hits and gems > 0 and t1 > found[hits[0]][0] + WITHIN:
        return []
    return hits


def cards_won(found: list[tuple[datetime, int]], first_of: dict[datetime, int], at: str, since: str | None,
              card_wins: frozenset[int] | set[int]) -> int:
    """How many cards the wins reported since the change before a scan gave."""
    return sum(w in card_wins for i in _since(found, at, since)
               for w in range(first_of.get(*found[i]), found[i][1] + 1))


def annotate_several(parts: list[dict], found: list[tuple[datetime, int]], first_of: dict[datetime, int], since: str | None,
                     card_wins: frozenset[int] | set[int], gold_of: dict[int, int], gems: int = 0) -> None:
    """Several wins in one scan ("Daily wins 10-15"): `parts`, the entries of one scan, name
    the received cards after them when they are exactly as many as those wins give, with nothing
    else in the entry. The wins' gold moves to it. Otherwise nothing is named: the wins are taken
    out of `found`, so a card is not said to be the last win's."""
    hits = _since(found, parts[0]["at"], since, gems)
    if not hits:
        return
    won = [w for i in hits for w in range(first_of.get(*found[i]), found[i][1] + 1)]
    first, n = won[0], won[-1]
    if won != list(range(first, n + 1)):
        return  # of two days
    cards = sum(w in card_wins for w in won)
    if first == n or cards < 2:
        return  # one win, or one card among them: named as usual
    for i in reversed(hits):
        found.pop(i)
    for e in parts:
        if not is_plain(e.get("title")) or any(e.get(k) for k in ("opened", "packs", "wildcards", "vault", "duplicates")):
            continue
        if any(c["delta"] < 0 for c in e.get("cards", [])) or sum(c["delta"] for c in e.get("cards", [])) != cards:
            continue
        e["daily_win"], e["first_win"], e["title"] = n, first, f"Daily wins {first}\u2013{n}"
        gold = sum(gold_of.get(w, 0) for w in won)
        if e is not parts[0]:  # split() leaves the scan's gold with its first part
            parts[0]["gold"], e["gold"] = parts[0].get("gold", 0) - gold, e.get("gold", 0) + gold
        return


def annotate(entry: dict, found: list[tuple[datetime, int]], since: str | None,
             card_wins: frozenset[int] | set[int] = CARD_WINS, gems: int = 0) -> None:
    """Name a plain entry of one received card after the daily win that gave it: the only card win
    since the entry before it (`since`, its time). Each win names one entry: it is taken out of
    `found` once used."""
    if not is_plain(entry.get("title")) or entry.get("opened") or entry.get("packs"):
        return
    gained = sum(c["delta"] for c in entry.get("cards", []) if c["delta"] > 0)
    past_four = sum((entry.get("duplicates") or {}).values())
    if gained + past_four != 1 or any(c["delta"] < 0 for c in entry.get("cards", [])):
        return  # only the win's one card: with more, which one was the win's isn't known (never one entry for both)
    hits = [i for i in _since(found, entry["at"], since, gems) if found[i][1] in card_wins]
    if len(hits) != 1:
        return  # no win whose reward holds a card: it came from something else. Several: not all there
    if entry.get("cards") and entry.get("vault") and _t(entry["at"]) > found[hits[0]][0] + WITHIN:
        return  # a late scan with a copy past four besides: either may be the win's
    n = found.pop(hits[0])[1]
    entry["daily_win"] = n
    entry["title"] = f"Daily win {n}"


def merge(entries: list[dict], points: dict[str, list], card_wins: frozenset[int] | set[int]) -> list[dict]:
    """Daily wins next to each other in History, of one day: one "Daily wins 5\u201315" entry, at the
    last one's time. Not when a win that gives a card is missing in between: its card is in another
    entry. Each card keeps the change it came with (`src`), as with crafts."""
    times = sorted((_t(at), reset) for at, (_, reset) in points.items())

    def day(e: dict) -> str | None:
        i = bisect_right(times, _t(e["at"]), key=lambda t: t[0])
        return times[i - 1][1] if i else None

    def only_win(e: dict) -> bool:
        return bool(e.get("daily_win")) and not any(
            e.get(k) for k in ("opened", "packs", "cosmetics", "jump_in", "event", "draft"))

    def cards(e: dict) -> list[dict]:
        src = {"id": e.get("id"), "at": e["at"], "since": e.get("since")}
        return [{"src": src, **c} for c in e.get("cards", [])]

    out: list[dict] = []
    for e in entries:
        last = out[-1] if out else None
        if last and only_win(last) and only_win(e) and day(last) == day(e):
            first, then = last.get("first_win", last["daily_win"]), e.get("first_win", e["daily_win"])
            if last["daily_win"] < then and not any(w in card_wins for w in range(last["daily_win"] + 1, then)):
                both = {k: dict(Counter(last.get(k) or {}) + Counter(e.get(k) or {})) for k in ("wildcards", "duplicates")}
                out[-1] = {**e, **both, "cards": cards(last) + cards(e), "first_win": first, "merged": merged(last, e),
                           "gold": last.get("gold", 0) + e.get("gold", 0), "gems": last.get("gems", 0) + e.get("gems", 0),
                           "vault": round(last.get("vault", 0) + e.get("vault", 0), 2),
                           "title": f"Daily wins {first}\u2013{e['daily_win']}"}
                continue
        out.append(e)
    return out


def annotate_gold(entry: dict, found: list[tuple[datetime, int]], since: str | None,
                  gold_of: dict[int, int]) -> dict | None:
    """A gold win's reward as an entry of its own: the latest win since the entry before (as for
    cards) whose gold (`gold_of`: win -> gold, from the log's descriptions) the entry gained at
    least. Only that much moves; the rest stays where it was. A gold-only entry of just that
    amount is renamed instead. Returns the new entry, if one was made."""
    gold = entry.get("gold") or 0
    if gold <= 0 or entry.get("event") or entry.get("jump_in") or entry.get("daily_win"):
        return None
    at, after = _t(entry["at"]), _t(since) if since else None
    hits = [i for i, (t, n) in enumerate(found)
            if t <= at <= t + WITHIN and (after is None or t > after) and gold_of.get(n)]
    if not hits:
        return None
    n = found[hits[-1]][1]
    if gold < gold_of[n]:
        return None
    found.pop(hits[-1])
    alone = (gold == gold_of[n] and not entry.get("gems") and not any(entry.get(k) for k in
             ("cards", "opened", "packs", "wildcards", "duplicates", "vault")) and is_plain(entry.get("title")))
    if alone:
        entry["daily_win"], entry["title"] = n, f"Daily win {n}"
        return None
    win = {**own_entry(entry), "gold": gold_of[n], "daily_win": n, "title": f"Daily win {n}"}
    entry["gold"] = gold - gold_of[n]
    return win
