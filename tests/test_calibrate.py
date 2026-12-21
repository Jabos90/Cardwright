"""Calibration: questions with real trade-offs, and a fit that recovers the settings behind the answers."""

import math
import random

from cardwright.core import calibrate as cal

TRUTH = {**cal.defaults(), "uncommon": 2.0, "rare": 8.0, "mythic": 30.0, "exclusive": 1.5,
         "decks": 1.0, "new": 0.6, "odds": 0.7, "beta": 6.0}


def pick(a, b, truth, rng):
    va, vb = cal.value(a, truth), cal.value(b, truth)
    pa = 1 / (1 + math.exp(-truth["beta"] * (math.log(va) - math.log(vb))))
    return "a" if rng.random() < pa else "b"


def ladder(lad, truth, rng):
    """Bisection over the steps, as the page asks it: answers given."""
    lo, hi, out = 0, len(lad["steps"]) - 1, []
    while lo <= hi:
        mid = (lo + hi) // 2
        a, b = cal.bundle(lad["hi"], 1), cal.bundle(lad["lo"], lad["steps"][mid])
        p = pick(a, b, truth, rng)
        out.append({"kind": "cards", "a": a, "b": b, "pick": p})
        if p == "a":
            lo = mid + 1  # one card beats mid of the lower: ask more of them
        else:
            hi = mid - 1
    return out


def round_of(seed, truth, rng, ladders=True):
    q = cal.questions(seed=seed, ladders=ladders)
    answers = [x for lad in q["ladders"] for x in ladder(lad, truth, rng)]
    for pq in q["packs"][: q["count"] - len(answers)]:
        answers.append({**pq, "pick": pick(pq["a"], pq["b"], truth, rng)})
    return answers


def test_ladders_take_few_questions_and_fill_to_the_count():
    rng = random.Random(3)
    answers = round_of(1, TRUTH, rng)
    bundles = [a for a in answers if a["kind"] == "cards"]
    assert len(answers) == cal.QUESTIONS and 4 <= len(bundles) <= 12


def test_every_pack_pair_is_a_trade_off():
    samples = cal._samples(cal.defaults(), random.Random(0))
    for seed in range(3):
        for q in cal.questions(seed=seed)["packs"]:
            assert cal.trade_off(q["a"], q["b"], samples, 0.05)


def test_a_pack_better_in_every_respect_is_not_asked():
    rare = lambda c: {"rarity": "rare", "chance": c, "exclusive": False, "decks": 2}  # noqa: E731
    a = {"cards": [rare(0.012)], "new": 3}
    b = {"cards": [rare(0.012), {**rare(0.011), "decks": 1}], "new": 4}
    assert not cal.trade_off(a, b, cal._samples(cal.defaults(), random.Random(0)))


def test_fit_recovers_the_settings_behind_consistent_answers():
    rng = random.Random(7)
    answers = round_of(0, TRUTH, rng) + [a for s in range(1, 4) for a in round_of(s, TRUTH, rng, ladders=False)]
    got = cal.fit(answers)
    w = got["weights"]
    assert w["common"] == 1 and 1.3 < w["uncommon"] < 3 and 5 < w["rare"] < 13 and 15 < w["mythic"] < 50
    assert 0.5 < got["odds"] < 0.95 and 25 < got["new"] < 120 and 40 < got["decks"] < 200


def test_no_answers_keeps_the_defaults():
    got = cal.fit([])
    d = cal.defaults()
    assert got["weights"]["rare"] == round(d["rare"], 2) and got["odds"] == d["odds"]
