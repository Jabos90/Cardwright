"""Update checks, with GitHub faked."""

import pytest

from cardwright import __version__, updates


@pytest.fixture
def github(monkeypatch):
    calls = []
    release = {"tag_name": "v9.0.0", "html_url": "https://github.com/someone/cardwright/releases/tag/v9.0.0"}

    def fetch(repo):
        calls.append(repo)
        return release

    monkeypatch.setattr(updates, "_fetch", fetch)
    monkeypatch.setattr(updates, "_state", {"checked": 0.0, "done": False, "latest": None, "url": None, "asset": None, "notes": "", "error": None})
    return calls, release


def test_versions_compare_as_numbers():
    assert updates.newer("0.10.0", "0.9.1") and updates.newer("v1.0", "0.9")
    assert not updates.newer("0.1.0", "0.1.0") and not updates.newer("0.1", "0.1.0")
    assert not updates.newer(None) and not updates.newer("nightly")


def test_nothing_is_asked_before_publishing(github, monkeypatch):
    calls, _ = github
    monkeypatch.setattr(updates, "REPO", None)
    updates.check(force=True)
    s = updates.status(True)
    assert calls == [] and s["published"] is False and s["newer"] is False and s["current"] == __version__


def test_newer_release_asked_once_per_run(github, monkeypatch):
    calls, _ = github
    monkeypatch.setattr(updates, "REPO", "someone/cardwright")
    updates.check()
    updates.check()
    s = updates.status(True)
    assert calls == ["someone/cardwright"]
    assert s["newer"] and s["latest"] == "9.0.0" and s["url"].endswith("/tag/v9.0.0")
    assert updates.status(False)["newer"] is False  # turned off: nothing shown


def test_link_stays_on_the_repository(github, monkeypatch):
    _, release = github
    release["html_url"] = "https://example.com/elsewhere"
    monkeypatch.setattr(updates, "REPO", "someone/cardwright")
    updates.check(force=True)
    assert updates.status(True)["url"] == "https://github.com/someone/cardwright/releases"


def test_no_release_yet_is_not_an_error(monkeypatch):
    """The repository exists before its first release: GitHub answers 404, nothing is newer."""
    import urllib.error

    def fetch(repo):
        raise urllib.error.HTTPError(f"https://api.github.com/repos/{repo}/releases/latest", 404, "Not Found", {}, None)
    monkeypatch.setattr(updates, "_fetch", fetch)
    monkeypatch.setattr(updates, "_state", {"checked": 0.0, "done": False, "latest": None, "url": None, "asset": None, "notes": "", "error": None})
    monkeypatch.setattr(updates, "REPO", "someone/cardwright")
    updates.check(force=True)
    s = updates.status(True)
    assert s["error"] is None and s["newer"] is False
