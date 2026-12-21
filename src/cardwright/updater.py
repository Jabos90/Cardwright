"""Installs a newer release in place (docs/plan-updater.md): download its zip from GitHub, check it,
swap the files next to Cardwright.exe, restart. Only the packaged app updates itself; data/ is
never touched. Any failure before the restart leaves the old version as it was.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable

from . import __version__, paths, updates

MAX_BYTES = 300_000_000  # a release zip is about 13 MB
NEEDED = ("Cardwright.exe", "cardwright-reader.exe")
OLD = ".old"  # suffix of the files the update replaced, deleted by the new version at start

# Set by server.main: stop_app lets go of the port (so the new version starts as the only one),
# exit_app then ends this process once the new one is started.
stop_app: Callable[[], None] | None = None
exit_app: Callable[[], None] | None = None
args: list[str] = []  # the options this run was started with, kept for the new version

_lock = threading.Lock()
_state: dict = {"phase": "idle", "version": None, "done": 0, "total": 0, "error": None}


class UpdateError(Exception):
    pass


def state() -> dict:
    return dict(_state)


def start() -> dict:
    """Begin installing the newer release in the background; the page follows state()."""
    asset = updates.asset()
    with _lock:
        if _state["phase"] in ("downloading", "installing", "restarting"):
            return state()
        if not paths.FROZEN:
            return _fail("Cardwright runs from source here. Update it from the repository.")
        if asset is None:
            return _fail("No newer release to install.")
        _state.update(phase="downloading", version=updates.status(True)["latest"], done=0, total=asset["size"], error=None)
    threading.Thread(target=_run, args=(asset, paths.APP_DIR), daemon=True).start()
    return state()


def _fail(text: str) -> dict:
    _state.update(phase="error", error=text)
    return state()


def _run(asset: dict, app: Path) -> None:
    work = paths.DATA / "update"
    try:
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        z = download(asset, work / "release.zip", lambda done: _state.update(done=done))
        _state.update(phase="installing", done=0, total=0)
        new = unpack(z, work / "new", lambda done, total: _state.update(done=done, total=total))
        swap(new, app)
    except (UpdateError, OSError, zipfile.BadZipFile) as e:
        _fail(str(e))
        print(f"[update] not installed: {_state['error']}", flush=True)
        return
    _state["phase"] = "restarting"
    print(f"[update] {__version__} -> {_state['version']}: restarting", flush=True)
    if stop_app:
        stop_app()
    try:
        relaunch(app)
    except OSError as e:
        print(f"[update] the new version did not start: {e}", flush=True)
    if exit_app:
        exit_app()


def download(asset: dict, dest: Path, progress: Callable[[int], None] = lambda n: None) -> Path:
    req = urllib.request.Request(asset["url"], headers={"User-Agent": updates.HEADERS["User-Agent"]})
    h, done = hashlib.sha256(), 0
    with urllib.request.urlopen(req, timeout=30) as r, dest.open("wb") as f:
        while chunk := r.read(1 << 16):
            done += len(chunk)
            if done > MAX_BYTES:
                raise UpdateError("The download is far larger than a release.")
            h.update(chunk)
            f.write(chunk)
            progress(done)
    if asset.get("size") and done != asset["size"]:
        raise UpdateError(f"The download stopped early, after {done / 1024**2:.1f} of {asset['size'] / 1024**2:.1f} MB.")
    if asset.get("sha256") and h.hexdigest() != asset["sha256"]:
        raise UpdateError("The download does not match the checksum GitHub lists for it.")
    return dest


def unpack(z: Path, into: Path, progress: Callable[[int, int], None] = lambda done, total: None) -> Path:
    """The release's files, checked: all under Cardwright/, no data/, nothing leaving the folder.
    progress(bytes written, bytes in all) follows the unpacking, which is most of installing."""
    with zipfile.ZipFile(z) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        rel = []
        for n in names:
            p = PurePosixPath(n)
            if p.is_absolute() or ".." in p.parts or "\\" in n or ":" in n or len(p.parts) < 2 or p.parts[0] != "Cardwright":
                raise UpdateError(f"The release holds an unexpected file, {n}.")
            if p.parts[1].lower() == "data":
                raise UpdateError("The release holds a data folder.")
            rel.append(PurePosixPath(*p.parts[1:]))
        missing = [f for f in NEEDED if PurePosixPath(f) not in rel]
        if missing:
            raise UpdateError(f"The release lacks {', '.join(missing)}.")
        shutil.rmtree(into, ignore_errors=True)
        total, done = sum(zf.getinfo(n).file_size for n in names), 0
        progress(0, total)
        for n, r in zip(names, rel):
            target = into.joinpath(*r.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(n) as src, target.open("wb") as dst:
                while chunk := src.read(1 << 20):
                    dst.write(chunk)
                    done += len(chunk)
                    progress(done, total)
    return into


def swap(new: Path, app: Path) -> None:
    """Put the new files in place. A file already there is renamed to <name>.old first (Windows
    lets a running exe be renamed); on any failure every renamed file goes back."""
    done: list[tuple[Path, Path | None]] = []  # (target, its .old copy or None if it was new)
    try:
        for src in sorted(p for p in new.rglob("*") if p.is_file()):
            target = app / src.relative_to(new)
            target.parent.mkdir(parents=True, exist_ok=True)
            old = None
            if target.exists():
                old = target.with_name(target.name + OLD)
                if old.exists():
                    old.unlink()  # left from an earlier update and no longer running
                target.rename(old)
            done.append((target, old))
            shutil.move(str(src), str(target))
    except OSError as e:
        for target, old in reversed(done):
            try:
                if target.exists():
                    target.unlink()
                if old is not None:
                    old.rename(target)
            except OSError:
                pass
        name = Path(e.filename).name if getattr(e, "filename", None) else "a file"
        why = str(e.strerror or e).rstrip(".")
        why = why[:1].upper() + why[1:]
        raise UpdateError(f"Could not replace {name}. {why}.") from None


def relaunch(app: Path) -> None:
    """Start the new Cardwright.exe on its own (no new browser tab: the open page reloads itself)."""
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}  # a fresh start, not this exe's unpacked files
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    keep = [a for a in args if a != "--no-browser"]
    subprocess.Popen([str(app / "Cardwright.exe"), *keep, "--no-browser"], cwd=app, env=env, creationflags=flags,
                     close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _replaced(app: Path) -> list[Path]:
    """The .old files next to the app and in its folders, data/ left out."""
    found = []
    for d, dirs, files in os.walk(app):
        dirs[:] = [x for x in dirs if not (Path(d) == app and x.lower() == "data")]
        found += [Path(d) / f for f in files if f.endswith(OLD)]
    return found


def clean_up(app: Path = paths.APP_DIR, data: Path = paths.DATA, tries: int = 30) -> None:
    """At start: delete what the last update replaced (an old exe may take a moment to exit)."""
    import time
    for _ in range(tries):
        left = _replaced(app)
        for p in left:
            try:
                p.unlink()
            except OSError:
                pass
        if not any(p.exists() for p in left):
            break
        time.sleep(1)
    shutil.rmtree(data / "update", ignore_errors=True)
