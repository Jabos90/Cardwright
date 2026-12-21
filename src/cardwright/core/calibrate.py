"""Calibration: the booster ranking's settings fitted to the user's own choices.

Choice-based conjoint analysis: the user picks the better of two options many times; one
maximum-likelihood fit finds every setting at once, trade-offs between them included. The model
is the ranking's own (boosters.card_value and the new-cards bonus), and the chance of picking A is
logistic in the difference of the two options' log values:

    P(A) = 1 / (1 + exp(-beta * (ln value(A) - ln value(B))))

"About equal" counts half for each side. A weak prior pulls every setting toward the defaults, so
a few answers cannot run a setting off to an extreme, and many answers outweigh it.

Two kinds of question:
- cards: guaranteed bundles ("1 needed rare" or "4 needed commons"): only the rarity weights;
- packs: what a pack may give (needed cards with their chance per pack, whether only this set has
  them, how many decks need them, how many of its 8 cards are new to you): every setting.
"""

from __future__ import annotations

import math
import random

from ..carddb import Rarity
from .boosters import (DEFAULT_DECKS, DEFAULT_EXCLUSIVE, DEFAULT_NEW_BONUS, DEFAULT_ODDS, DEFAULT_WEIGHTS,
                       PACK_SIZE, FALLBACK_MYTHIC, card_value)

RARITIES = ("common", "uncommon", "rare", "mythic")
_R = {"common": Rarity.COMMON, "uncommon": Rarity.UNCOMMON, "rare": Rarity.RARE, "mythic": Rarity.MYTHIC}
QUESTIONS = 40

# the parameter vector, on a log scale: weights relative to a common, exclusive above 1, the rest
NAMES = ("uncommon", "rare", "mythic", "exclusive", "decks", "new", "odds", "beta")
PRIOR_SD = 1.0  # on the log scale: a factor of e either way is unremarkable


def defaults() -> dict:
    w = {k: DEFAULT_WEIGHTS[_R[k]] / DEFAULT_WEIGHTS[Rarity.COMMON] for k in RARITIES}
    return {**w, "exclusive": DEFAULT_EXCLUSIVE, "decks": DEFAULT_DECKS, "new": DEFAULT_NEW_BONUS,
            "odds": DEFAULT_ODDS, "beta": 3.0}


def _to_vec(p: dict) -> list[float]:
    return [math.log(p["uncommon"]), math.log(p["rare"]), math.log(p["mythic"]), math.log(max(1e-6, p["exclusive"] - 1)),
            math.log(max(1e-6, p["decks"])), math.log(max(1e-6, p["new"])), math.log(p["odds"]), math.log(p["beta"])]


def _from_vec(x: list[float]) -> dict:
    e = [math.exp(max(-30.0, min(30.0, v))) for v in x]
    return {"common": 1.0, "uncommon": e[0], "rare": e[1], "mythic": e[2], "exclusive": 1 + e[3],
            "decks": e[4], "new": e[5], "odds": e[6], "beta": e[7]}


def value(option: dict, p: dict) -> float:
    """An option's worth under settings p (the ranking's formula)."""
    total = sum(card_value(p[c["rarity"]], c.get("chance") or 1.0, bool(c.get("exclusive")), int(c.get("decks") or 1),
                           p["exclusive"], p["odds"], p["decks"]) for c in option["cards"])
    return total * (1 + p["new"] * (option.get("new") or 0) / PACK_SIZE)


def _loglik(x: list[float], answers: list[dict], prior: list[float]) -> float:
    p = _from_vec(x)
    ll = 0.0
    for a in answers:
        va, vb = value(a["a"], p), value(a["b"], p)
        if va <= 0 or vb <= 0:
            continue
        z = p["beta"] * (math.log(va) - math.log(vb))
        la = -math.log1p(math.exp(-z)) if z > -30 else z  # log P(A)
        lb = -math.log1p(math.exp(z)) if z < 30 else -z  # log P(B)
        ll += {"a": la, "b": lb}.get(a["pick"], (la + lb) / 2)
    ll -= sum((v - m) ** 2 for v, m in zip(x, prior)) / (2 * PRIOR_SD ** 2)
    return ll


def _nelder_mead(f, x0: list[float], step: float = 0.5, iters: int = 4000, tol: float = 1e-7) -> list[float]:
    """Minimise f (plain Nelder-Mead: no outside packages)."""
    n = len(x0)
    pts = [list(x0)] + [[v + (step if i == j else 0.0) for j, v in enumerate(x0)] for i in range(n)]
    vals = [f(q) for q in pts]
    for _ in range(iters):
        order = sorted(range(n + 1), key=vals.__getitem__)
        pts, vals = [pts[i] for i in order], [vals[i] for i in order]
        if abs(vals[-1] - vals[0]) < tol:
            break
        c = [sum(q[j] for q in pts[:-1]) / n for j in range(n)]
        refl = [c[j] + (c[j] - pts[-1][j]) for j in range(n)]
        fr = f(refl)
        if fr < vals[0]:
            exp_ = [c[j] + 2 * (c[j] - pts[-1][j]) for j in range(n)]
            fe = f(exp_)
            pts[-1], vals[-1] = (exp_, fe) if fe < fr else (refl, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = refl, fr
        else:
            con = [c[j] + 0.5 * (pts[-1][j] - c[j]) for j in range(n)]
            fc = f(con)
            if fc < vals[-1]:
                pts[-1], vals[-1] = con, fc
            else:  # shrink toward the best
                pts = [pts[0]] + [[pts[0][j] + 0.5 * (q[j] - pts[0][j]) for j in range(n)] for q in pts[1:]]
                vals = [vals[0]] + [f(q) for q in pts[1:]]
    return pts[min(range(n + 1), key=vals.__getitem__)]


def fit(answers: list[dict]) -> dict:
    """The settings that best explain the answers ({"a": option, "b": option, "pick": "a"|"b"|"equal"})."""
    prior = _to_vec(defaults())
    best = _nelder_mead(lambda x: -_loglik(x, answers, prior), prior)
    best = _nelder_mead(lambda x: -_loglik(x, answers, prior), best, step=0.2)  # restart: settles it
    p = _from_vec(best)
    # the ranking's own units: a common's weight stays 1; percentages for the two bonuses
    return {"weights": {k: round(p[k], 2) for k in RARITIES}, "exclusive": round(p["exclusive"], 2),
            "decks": round(p["decks"] * 100), "new": round(p["new"] * 100), "odds": round(p["odds"], 2),
            "consistency": round(p["beta"], 2), "answers": len(answers)}


# -- questions -----------------------------------------------------------------------------

# a needed card's chance per pack: slots / pool size, pools as Arena's sets have them
_POOL = {"common": (80, 110), "uncommon": (90, 130), "rare": (55, 110), "mythic": (20, 40)}
_SLOTS = {"common": 5.0, "uncommon": 2.0, "rare": 1 - 1 / FALLBACK_MYTHIC, "mythic": 1 / FALLBACK_MYTHIC}

# Guaranteed bundles, asked by bisection: "1 rare or n uncommons?" over these n, so no answer is
# implied by an earlier one. A single card against one of the next rarity down has no trade-off.
LADDERS = [("uncommon", "common", [2, 3, 4, 6, 8]), ("rare", "uncommon", [2, 3, 4, 5, 7]),
           ("mythic", "rare", [2, 3, 4]), ("rare", "common", [5, 8, 12, 16, 24])]


def _card(rng: random.Random, rarity: str, exclusive: bool | None = None, decks: int | None = None) -> dict:
    return {"rarity": rarity, "chance": round(_SLOTS[rarity] / rng.randint(*_POOL[rarity]), 4),
            "exclusive": rng.random() < 0.4 if exclusive is None else exclusive,
            "decks": rng.choice((1, 1, 1, 2, 2, 3)) if decks is None else decks}


def _sorted(cards: list[dict]) -> list[dict]:
    order = {r: i for i, r in enumerate(reversed(RARITIES))}
    return sorted(cards, key=lambda c: (order[c["rarity"]], -c["chance"]))


def _design(rng: random.Random) -> tuple[dict, dict]:
    """A pair built around one trade-off; the rest of the two packs is alike."""
    new = rng.randint(1, 7)
    near = lambda: max(0, min(8, new + rng.choice((-1, 0, 0, 1))))  # noqa: E731
    kind = rng.choice(("rarity", "rarity", "exclusive", "decks", "new", "new", "count", "mixed"))
    if kind == "rarity":  # a rarer card against a likelier one
        hi, lo = rng.choice((("mythic", "rare"), ("rare", "uncommon"), ("uncommon", "common"), ("mythic", "uncommon")))
        ex, dk = rng.random() < 0.4, rng.choice((1, 1, 2))
        a, b = [_card(rng, hi, ex, dk)], [_card(rng, lo, ex, dk)]
    elif kind == "exclusive":  # only in this set, against a likelier card found elsewhere too
        r = rng.choice(("uncommon", "rare", "rare", "mythic"))
        a, b = [_card(rng, r, True, 1)], [_card(rng, r, False, 1)]
        if a[0]["chance"] > b[0]["chance"]:
            a[0]["chance"], b[0]["chance"] = b[0]["chance"], a[0]["chance"]
    elif kind == "decks":  # a card several decks need, against a rarer or likelier one
        r = rng.choice(("uncommon", "rare", "rare"))
        a = [_card(rng, r, False, rng.choice((2, 3)))]
        b = [_card(rng, rng.choice((r, "mythic" if r == "rare" else "rare")), False, 1)]
    elif kind == "new":  # a likelier needed card, against more new cards
        r = rng.choice(("uncommon", "rare", "rare", "mythic"))
        ex, dk = rng.random() < 0.4, rng.choice((1, 1, 2))
        x, y = _card(rng, r, ex, dk), _card(rng, r, ex, dk)
        x["chance"] = round(y["chance"] * rng.uniform(1.15, 1.8), 4)
        return {"cards": [x], "new": rng.randint(0, 2)}, {"cards": [y], "new": rng.randint(6, 8)}
    elif kind == "count":  # two cards against one rarer card
        hi, lo = rng.choice((("rare", "uncommon"), ("mythic", "rare"), ("rare", "common"), ("uncommon", "common")))
        a, b = [_card(rng, hi)], [_card(rng, lo), _card(rng, lo)]
    else:  # anything; the trade-off check below decides
        n = lambda: rng.choice((1, 1, 2, 2, 3))  # noqa: E731
        a = [_card(rng, rng.choices(RARITIES, weights=(3, 3, 4, 2))[0]) for _ in range(n())]
        b = [_card(rng, rng.choices(RARITIES, weights=(3, 3, 4, 2))[0]) for _ in range(n())]
    return {"cards": _sorted(a), "new": near()}, {"cards": _sorted(b), "new": near()}


def _samples(center: dict, rng: random.Random, n: int = 100) -> list[dict]:
    """Plausible settings around center: the spread a person's answers might come from."""
    x0 = _to_vec(center)
    return [_from_vec([v + rng.gauss(0, 0.8) for v in x0]) for _ in range(n)]


def trade_off(a: dict, b: dict, samples: list[dict], least: float = 0.2) -> bool:
    """Whether each option wins under at least `least` of the plausible settings. A pack that is
    as good or better in every respect wins under all of them: no trade-off, nothing learned."""
    wins = sum(value(a, p) > value(b, p) for p in samples) / len(samples)
    return least <= wins <= 1 - least


def questions(seed: int | None = None, count: int = QUESTIONS, center: dict | None = None,
              ladders: bool = True) -> dict:
    """The bundle ladders (asked by bisection in the page) and enough pack pairs to fill `count`
    questions. center: the settings to aim at (the fit so far, when refining)."""
    rng = random.Random(seed)
    center = {**defaults(), **(center or {})}
    samples = _samples(center, random.Random(rng.random()))
    packs = []
    while len(packs) < count:
        a, b = _design(rng)
        if not trade_off(a, b, samples) or abs(math.log(value(a, center) / value(b, center))) > 1.0:
            continue
        if rng.random() < 0.5:
            a, b = b, a
        packs.append({"kind": "packs", "a": a, "b": b})
    out = {"count": count, "packs": packs, "ladders": []}
    if ladders:
        out["ladders"] = [{"hi": hi, "lo": lo, "steps": steps, "flip": rng.random() < 0.5} for hi, lo, steps in LADDERS]
    return out


def bundle(rarity: str, n: int) -> dict:
    return {"cards": [{"rarity": rarity} for _ in range(n)]}
