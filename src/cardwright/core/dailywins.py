"""Daily wins in History (docs/plan-daily-wins-in-history.md): after every match Arena reports the
daily win count, and Cardwright scans right then, so a change taken just after a count went up
holds that win's reward. A card win's entry is named after it: "Daily win 7"."""

from __future__ import annotations

from datetime import datetime, timedelta

from .history import is_plain, own_entry

# The wins whose reward holds a card (Arena's daily track; the log's own descriptions, when it has
# them, take precedence): a card that comes with any other win came from something else, such as a
# mastery level the match finished.
CARD_WINS = frozenset({5, 7, 9, 11, 13, 15})
WITHIN = timedelta(minutes=5)  # the scan follows the status at once; a little room for a slow scan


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


def cards_won(found: list[tuple[datetime, int]], first_of: dict[datetime, int], at: str, since: str | None,
              card_wins: frozenset[int] | set[int]) -> int:
    """How many cards the wins last reported before a scan gave."""
    t1, after = _t(at), _t(since) if since else None
    hits = [(t, n) for t, n in found if t <= t1 <= t + WITHIN and (after is None or t > after)]
    if not hits:
        return 0
    t, n = hits[-1]
    return sum(w in card_wins for w in range(first_of.get(t, n), n + 1))


def annotate_several(parts: list[dict], found: list[tuple[datetime, int]], first_of: dict[datetime, int], since: str | None,
                     card_wins: frozenset[int] | set[int], gold_of: dict[int, int]) -> None:
    """Several wins reported at once ("Daily wins 10-15"): `parts`, the entries of one scan, name
    the received cards after them when they are exactly as many as those wins give, with nothing
    else in the entry. The wins' gold moves to it. Otherwise nothing is named: the wins are taken
    out of `found`, so a card is not said to be the last win's."""
    at, after = _t(parts[0]["at"]), _t(since) if since else None
    hits = [i for i, (t, n) in enumerate(found) if t <= at <= t + WITHIN and (after is None or t > after)]
    if not hits:
        return
    t, n = found[hits[-1]]
    first = first_of.get(t, n)
    won = range(first, n + 1)
    cards = sum(w in card_wins for w in won)
    if first == n or cards < 2:
        return  # one win, or one card among them: named as usual
    found.pop(hits[-1])
    for e in parts:
        if not is_plain(e.get("title")) or any(e.get(k) for k in ("opened", "packs", "wildcards", "vault", "duplicates")):
            continue
        if any(c["delta"] < 0 for c in e.get("cards", [])) or sum(c["delta"] for c in e.get("cards", [])) != cards:
            continue
        e["daily_win"], e["title"] = n, f"Daily wins {first}\u2013{n}"
        gold = sum(gold_of.get(w, 0) for w in won)
        if e is not parts[0]:  # split() leaves the scan's gold with its first part
            parts[0]["gold"], e["gold"] = parts[0].get("gold", 0) - gold, e.get("gold", 0) + gold
        return


def annotate(entry: dict, found: list[tuple[datetime, int]], since: str | None,
             card_wins: frozenset[int] | set[int] = CARD_WINS) -> None:
    """Name a plain entry of received cards after the daily win reported last before it, since the
    entry before it (`since`, its time): the latest such win, so a gold win just before a card win
    doesn't take its place. Each win names one entry: it is taken out of `found` once used."""
    if not is_plain(entry.get("title")) or entry.get("opened") or entry.get("packs"):
        return
    gained = sum(c["delta"] for c in entry.get("cards", []) if c["delta"] > 0)
    past_four = sum((entry.get("duplicates") or {}).values())
    if gained + past_four != 1 or any(c["delta"] < 0 for c in entry.get("cards", [])):
        return  # only the win's one card: with more, which one was the win's isn't known (never one entry for both)
    at, after = _t(entry["at"]), _t(since) if since else None
    hits = [i for i, (t, _) in enumerate(found) if t <= at <= t + WITHIN and (after is None or t > after)]
    if not hits or found[hits[-1]][1] not in card_wins:
        return  # no win, or the win's reward holds no card: the card came from something else
    n = found.pop(hits[-1])[1]
    entry["daily_win"] = n
    entry["title"] = f"Daily win {n}"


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
