"""The updater (docs/plan-updater.md): what a release zip may hold, the swap and its rollback, the
checksum, the pop-up once per version, and the clean-up after a restart. No network: GitHub and
the download are faked."""

import hashlib
import io
import json
import zipfile

import pytest

from cardwright import paths, updater, updates


def release_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


GOOD = {"Cardwright/Cardwright.exe": b"new app", "Cardwright/cardwright-reader.exe": b"new reader",
        "Cardwright/README.txt": b"new readme", "Cardwright/extension/manifest.json": b"{}"}


def test_a_good_release_unpacks(tmp_path):
    z = tmp_path / "r.zip"; z.write_bytes(release_zip(GOOD))
    new = updater.unpack(z, tmp_path / "new")
    assert (new / "Cardwright.exe").read_bytes() == b"new app" and (new / "extension" / "manifest.json").exists()


@pytest.mark.parametrize("bad", [
    {"Cardwright/../evil.exe": b"x"}, {"Elsewhere/Cardwright.exe": b"x"}, {"Cardwright/data/settings.json": b"{}"},
    {"/Cardwright/x": b"x"}, {"Cardwright/C:/x": b"x"},
])
def test_a_release_cannot_reach_outside_or_into_data(tmp_path, bad):
    z = tmp_path / "r.zip"; z.write_bytes(release_zip({**GOOD, **bad}))
    with pytest.raises(updater.UpdateError):
        updater.unpack(z, tmp_path / "new")


def test_a_release_without_the_app_is_refused(tmp_path):
    z = tmp_path / "r.zip"; z.write_bytes(release_zip({"Cardwright/README.txt": b"x"}))
    with pytest.raises(updater.UpdateError, match="Cardwright.exe"):
        updater.unpack(z, tmp_path / "new")


def test_swap_keeps_the_old_files_aside_and_data_untouched(tmp_path):
    app = tmp_path / "app"; (app / "data").mkdir(parents=True)
    (app / "Cardwright.exe").write_bytes(b"old app"); (app / "data" / "settings.json").write_text("{}")
    z = tmp_path / "r.zip"; z.write_bytes(release_zip(GOOD))
    updater.swap(updater.unpack(z, tmp_path / "new"), app)
    assert (app / "Cardwright.exe").read_bytes() == b"new app" and (app / "Cardwright.exe.old").read_bytes() == b"old app"
    assert (app / "data" / "settings.json").read_text() == "{}"
    updater.clean_up(app, tmp_path / "data", tries=1)
    assert not (app / "Cardwright.exe.old").exists() and (app / "Cardwright.exe").exists()


def test_a_failed_swap_puts_everything_back(tmp_path, monkeypatch):
    app = tmp_path / "app"; app.mkdir()
    (app / "Cardwright.exe").write_bytes(b"old app"); (app / "README.txt").write_bytes(b"old readme")
    z = tmp_path / "r.zip"; z.write_bytes(release_zip(GOOD))
    new = updater.unpack(z, tmp_path / "new")
    real = updater.shutil.move

    def move(src, dst):
        if dst.endswith("cardwright-reader.exe"):
            raise PermissionError(13, "in use", dst)
        return real(src, dst)
    monkeypatch.setattr(updater.shutil, "move", move)
    with pytest.raises(updater.UpdateError, match=r"^Could not replace cardwright-reader\.exe\. In use\.$"):
        updater.swap(new, app)
    assert (app / "Cardwright.exe").read_bytes() == b"old app" and (app / "README.txt").read_bytes() == b"old readme"
    assert not list(app.glob("*.old")) and not (app / "cardwright-reader.exe").exists()


class Answer(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): self.close()


@pytest.mark.parametrize("digest, ok", [(None, True), ("right", True), ("0" * 64, False)])
def test_download_checks_size_and_checksum(tmp_path, monkeypatch, digest, ok):
    data = release_zip(GOOD)
    monkeypatch.setattr(updater.urllib.request, "urlopen", lambda req, timeout: Answer(data))
    sha = hashlib.sha256(data).hexdigest() if digest == "right" else digest
    asset = {"url": "https://github.com/x/y/releases/download/v9/Cardwright-9.0.0.zip", "size": len(data), "sha256": sha}
    if ok:
        assert updater.download(asset, tmp_path / "r.zip").read_bytes() == data
    else:
        with pytest.raises(updater.UpdateError, match="checksum"):
            updater.download(asset, tmp_path / "r.zip")
    with pytest.raises(updater.UpdateError, match="stopped early, after"):
        updater.download({**asset, "size": len(data) + 1, "sha256": None}, tmp_path / "r.zip")


@pytest.fixture
def released(monkeypatch):
    """GitHub answering with a newer release and its zip."""
    def fetch(repo):
        return {"tag_name": "v9.0.0", "html_url": f"https://github.com/{repo}/releases/tag/v9.0.0", "body": "## Fixed\n- a bug",
                "assets": [{"name": "Other.zip", "browser_download_url": f"https://github.com/{repo}/releases/download/v9.0.0/Other.zip"},
                           {"name": "Cardwright-9.0.0.zip", "size": 10, "digest": "sha256:ABC",
                            "browser_download_url": f"https://github.com/{repo}/releases/download/v9.0.0/Cardwright-9.0.0.zip"}]}
    monkeypatch.setattr(updates, "REPO", "someone/cardwright")
    monkeypatch.setattr(updates, "_fetch", fetch)
    monkeypatch.setattr(updates, "_state", {"checked": 0.0, "done": False, "latest": None, "url": None, "asset": None, "notes": "", "error": None})
    updates.check(force=True)


def test_the_release_zip_is_found(released):
    assert updates.asset() == {"url": "https://github.com/someone/cardwright/releases/download/v9.0.0/Cardwright-9.0.0.zip",
                               "size": 10, "sha256": "abc"}


def test_a_zip_elsewhere_is_not_used(monkeypatch):
    monkeypatch.setattr(updates, "REPO", "someone/cardwright")
    release = {"tag_name": "v9.0.0", "assets": [{"name": "Cardwright-9.0.0.zip", "browser_download_url": "https://example.com/Cardwright-9.0.0.zip"}]}
    assert updates._asset(release, "9.0.0") is None


def test_the_pop_up_comes_once_per_version(released, monkeypatch):
    s = updates.status(True, None)
    assert s["checked"] and s["offer"] and not s["installable"]  # run from source: the release page instead
    assert s["notes"] == "## Fixed\n- a bug"
    assert not updates.status(True, "9.0.0")["offer"] and updates.status(True, "8.0.0")["offer"]
    monkeypatch.setattr(paths, "FROZEN", True)
    assert updates.status(True, "9.0.0")["installable"]  # Options still offers it after "Not now"


def test_not_now_is_remembered(released):
    import threading
    from http.server import ThreadingHTTPServer
    from http.client import HTTPConnection
    from cardwright import server, settings, workspace
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = HTTPConnection("127.0.0.1", srv.server_address[1])
        c.request("POST", "/api/setup/updates", json.dumps({"dismiss": "9.0.0"}),
                  {"X-Cardwright": "1", "Content-Type": "application/json"})
        r = c.getresponse()
        assert r.status == 200 and json.loads(r.read())["updates"]["offer"] is False
        assert settings.load(workspace.DATA)["update_dismissed"] == "9.0.0"
        c.request("POST", "/api/setup/updates", json.dumps({"dismiss": "../x"}), {"X-Cardwright": "1"})
        r = c.getresponse(); r.read()
        assert r.status == 400
    finally:
        srv.shutdown()


def test_from_source_nothing_is_installed(released):
    assert updater.start()["phase"] == "error" and "source" in updater.state()["error"]


def test_the_test_feed_is_only_this_computer():
    assert updates._feed("http://127.0.0.1:8123/") == "http://127.0.0.1:8123"
    for other in ("http://evil.example:80", "https://127.0.0.1:8123", "http://127.0.0.1.evil.example:80", ""):
        assert updates._feed(other) is None


def test_unpack_reports_progress(tmp_path):
    z = tmp_path / "r.zip"
    z.write_bytes(release_zip({"Cardwright/Cardwright.exe": b"a" * 3000, "Cardwright/cardwright-reader.exe": b"b" * 1000}))
    seen = []
    updater.unpack(z, tmp_path / "new", lambda done, total: seen.append((done, total)))
    assert seen[0] == (0, 4000) and seen[-1] == (4000, 4000)
