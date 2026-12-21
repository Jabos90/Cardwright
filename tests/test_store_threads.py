"""The store's one connection is shared by the page's requests, the log watcher and scans:
reads and writes from many threads at once must not fail (sqlite3's "API misuse")."""
import threading
from datetime import datetime, timezone

from cardwright.store import Store


def test_many_threads_at_once(tmp_path):
    db = Store(tmp_path / "t.db")
    for i in range(20):
        db.put(f"k{i}", {"v": i})
        db.add_change(i, "2026-12-17T00:00:00+00:00", "test", {"n": i})
    errors = []

    def reader():
        try:
            for _ in range(300):
                db.get("k3"), db.changes(), db.scan_count(), db.has_scans(), db.decks(), db.latest_scan()
        except Exception as e:
            errors.append(e)

    def writer():
        try:
            for i in range(300):
                db.put("k3", {"v": i})
                db.add_scan(datetime.now(timezone.utc), "test", "{}")
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=reader) for _ in range(6)] + [threading.Thread(target=writer) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors[:3]
