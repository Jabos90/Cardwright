"""A whole Premier Draft as Arena logs it (made-up, tests/data/arena.py, shaped like a
real draft of 2026-12-21): joined with a Draft Token, 3 packs of 3 picks, 0-3, a prize of 50 gems and
a Dominaria pack, and an achievement's emote claimed on the way."""

from cardwright.logparse import excerpt, parse_files, parse_log, read_lines

from conftest import SAMPLES

DRAFT = SAMPLES / "draft.log"


def test_the_draft():
    st = parse_files(DRAFT)
    (run,) = st.drafts.values()
    assert run.event == "PremierDraft_DAR_20261215" and run.fee == {"tokens": {"DraftToken": -1}}
    assert [p["pick"] for p in run.picks] == [1, 2, 3] * 3 and [p["pack"] for p in run.picks] == [1] * 3 + [2] * 3 + [3] * 3
    assert [len(p["offered"]) for p in run.picks[:3]] == [3, 2, 1]
    assert all(p["grp_id"] in p["offered"] for p in run.picks)
    assert all(p["ok"] for p in run.picks) and [p.get("last", False) for p in run.picks] == [False] * 8 + [True]
    assert sorted(p["grp_id"] for p in run.picks) == sorted(run.pool) and (run.wins, run.losses) == (0, 3)
    (claim,) = st.event_claims.values()
    assert (claim.gems, claim.boosters) == (50, [{"set": "DAR", "count": 1}])
    assert "Achievement:Achievements_Core:RareDrafterReward" in st.cosmetic_sources.values()


def test_an_excerpt_of_it_is_the_same():
    lines = list(read_lines(DRAFT))
    a, b = parse_log(lines), parse_log(list(excerpt(lines)))
    assert [r.as_dict() for r in a.drafts.values()] == [r.as_dict() for r in b.drafts.values()]
