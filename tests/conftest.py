import shutil
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "data"))
import arena  # noqa: E402  (tests/data/arena.py)

# Made-up Arena files (docs/test-data.md), written once per test run and removed after it.
SAMPLES = arena.build(Path(tempfile.mkdtemp(prefix="cardwright-tests-")))


def pytest_unconfigure(config):
    shutil.rmtree(SAMPLES, ignore_errors=True)


@pytest.fixture(scope="session")
def sample_log() -> Path:
    p = SAMPLES / "Player.log"
    if not p.is_file():
        pytest.fail(f"made-up log missing in {SAMPLES}")
    return p


@pytest.fixture(scope="session")
def card_db():
    from cardwright.carddb import CardDB, CardDBError, find_card_db

    try:
        return CardDB(find_card_db(SAMPLES))
    except CardDBError as e:
        pytest.fail(f"made-up card database: {e}")


@pytest.fixture(scope="session")
def log_state(sample_log):
    from cardwright.logparse import parse_files

    return parse_files(sample_log)


@pytest.fixture(autouse=True)
def samples_only(monkeypatch, tmp_path):
    """Tests run against the made-up files, never Arena's live files."""
    from cardwright import workspace
    monkeypatch.setattr(workspace, "USE_ARENA", False)
    monkeypatch.setattr(workspace, "SAMPLES", SAMPLES)
    from cardwright import updates
    monkeypatch.setattr(updates, "REPO", None)  # no request to GitHub from a test (test_updates sets its own)
    # a fresh app database per test, filled from the made-up scan file
    monkeypatch.setattr(workspace, "DATA", tmp_path / "data")
    monkeypatch.setattr(workspace, "SCANS", SAMPLES)
