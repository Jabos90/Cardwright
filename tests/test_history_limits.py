"""History is kept under a size (the oldest records go) and is handed to the page in pages."""
from cardwright.store import Store


def test_prune_changes_drops_the_oldest_until_under(tmp_path):
    db = Store(tmp_path / "t.db")
    for i in range(400):
        db.add_change(i, f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}+00:00", "test", {"pad": "x" * 2000})
    full = db.used_bytes()
    assert db.prune_changes(full * 10) == 0  # under the limit: nothing goes
    gone = db.prune_changes(full // 2)
    left = [sid for sid, *_ in db.changes()]
    assert gone and db.used_bytes() <= full // 2
    assert left == list(range(400 - len(left), 400))  # the newest stay, in order


def test_prune_changes_on_an_empty_history(tmp_path):
    db = Store(tmp_path / "t.db")
    assert db.prune_changes(1) == 0  # the tables alone are over 1 byte: stops, nothing to delete
