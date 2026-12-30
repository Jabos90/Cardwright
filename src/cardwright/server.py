"""Local web server for the Cardwright UI. Binds to 127.0.0.1 only (ground rule 3).

Run: uv run python -m cardwright.server [--port N] [--no-browser] [--no-auto-scan]
     (address from data/settings.json, default http://127.0.0.1:27315)

Hardening for a local-only server:
- Host header must be 127.0.0.1 or localhost (blocks DNS-rebinding pages from reaching the API);
- state-changing requests are POST with a custom header, which a cross-site form cannot send.
"""

from __future__ import annotations

import json
from collections import Counter
import re
import atexit
import os
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import arena, paths, settings, updater, updates
from . import workspace as wsmod
from .core import calibrate
from .images import GB, Cache, ImageError
from .sources.memory import ReaderError
from .workspace import Workspace

HOST, PORT = "127.0.0.1", 27315  # replaced at start from data/settings.json (see settings.py)
EXTENSION_ORIGINS = ("moz-extension://", "chrome-extension://")  # the Cardwright browser extension
WEB = Path(__file__).resolve().parent / "web"
MANA = {f"/mana/{c}.svg": f"{c}.svg" for c in "WUBRGC"}  # symbols from Scryfall, see web/mana/README.md
_lock = threading.Lock()  # guards _ws and _version: held only for a moment, so requests never wait long
# scans and reloads take turns: a reload during a scan would read the stored scan from before it,
# and the next scan would record the same change again (a History entry twice). Requests do not
# take it: a scan (seconds) never holds up the page.
_work = threading.RLock()
_ws: Workspace | None = None
_version = 0  # bumped whenever what the page shows may have changed; the page polls it


def workspace() -> Workspace:
    global _ws
    with _lock:
        if _ws is not None:
            return _ws
    with _work:  # the first load
        with _lock:
            if _ws is None:
                _ws = Workspace.load()
            return _ws


def reload() -> None:
    global _ws, _version
    with _work:
        fresh = Workspace.load()
        with _lock:
            _ws = fresh
            _version += 1
    LIVE.poke()
    if fresh.new_precons:  # a precon arrived: its own scan, before anything else is bought
        print(f"[arena] new precon deck: quiet scan", flush=True)
        scan("Precon", quiet=True)


_ext_seen = -1e9  # last connection check from the extension's settings page


def scan(trigger: str, quiet: bool = False, visit: str | None = None) -> tuple[bool, str | None]:
    """Run one scan: (passed its checks, name of the failed check). quiet: print only a change
    (the quiet scans after leaving a view; a failure there is printed too, but briefly). visit: the
    stay in the deck views it belongs to (History puts crafts of one stay in one entry)."""
    global _version
    try:
        with _work:
            changed = workspace().scan_now(trigger, visit)  # the workspace of now, not of before the wait
        with _lock:
            _version += 1
        LIVE.poke()
    except ReaderError as e:
        print(f"[scan {trigger}] failed check {e.check}: {e}", flush=True)
        return False, e.check
    if changed or not quiet:
        print(f"[scan {trigger}] {'collection changed: stored' if changed else 'done, no change'}", flush=True)
    return True, None


def cache() -> Cache:
    conf = settings.load(wsmod.DATA)
    budget = int(float(conf["image_cache_gb"]) * GB) if conf["image_cache_limit"] else None
    return Cache(wsmod.DATA / "cache", wsmod.DATA / "symbols", budget)


# ---- watching Arena's log ---------------------------------------------------------------
# Pack openings and crafting are not logged, but view switches are. Leaving these views runs a
# quiet scan that is stored only if something changed (docs/plan-local-data-and-history.md).
CHECK_AFTER = {"BoosterChamber", "DeckBuilder", "Store", "PacketSelect"}  # PacketSelect: Jump In! picks
# an event prize: its cards are in the collection now. Quests and daily wins: Arena asks for
# their status after every match, which is when a daily-win or quest reward (a card, gold) is
# granted; the grant itself is not logged.
CHECK_ON = ("<== EventClaimPrize", "<== PeriodicRewardsGetStatus")
# an inventory change with a source in the log (a claimed reward, a mastery level...): scan, so it
# becomes its own History entry instead of merging with what comes next. Not for paying an
# event's entry (it belongs with the event) or an event prize (EventClaimPrize above).
_SOURCE = re.compile(r'"Changes"\s*:\s*\[\s*\{\s*"Source"\s*:\s*"(\w+)"')
SOURCE_SKIP = {"EventPayEntry", "EventReward"}
# a Jump In! offer: joining the event logs the first one (the second is only in memory); after
# both picks the course is logged with no choices left
_OFFER = re.compile(r'CurrentChoices\\?"\s*:\s*\[\s*\{')
_PICKED = re.compile(r'CurrentChoices\\?"\s*:\s*\[\s*\]\s*,\s*\\?"PacketsChosen\\?"\s*:\s*\[\s*\{')
# leaving the screen: any scene change, or a match starting (not a scene change)
_LEAVE = ("Client.SceneChange", "MatchGameRoomStateType_Playing")


def jump_in_result(line: str) -> dict | None:
    """The finished Jump In! deck in one logged course list (both packets picked): the packets
    and the deck's card counts, with the course it belongs to."""
    if "PacketsChosen" not in line or "CourseDeck" not in line:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(line, line.index("{"))
    except ValueError:
        return None
    courses = data.get("Courses") if isinstance(data, dict) else None
    if not isinstance(courses, list):
        courses = [data.get("Course") or data] if isinstance(data, dict) else []
    for c in courses:
        if not isinstance(c, dict) or not str(c.get("InternalEventName") or "").startswith("Jump_In"):
            continue
        js, deck = c.get("JumpStart") or {}, c.get("CourseDeck") or {}
        chosen = [p["packetName"] for p in js.get("PacketsChosen") or [] if isinstance(p, dict) and p.get("packetName")]
        main = deck.get("MainDeck") if isinstance(deck, dict) else None
        if len(chosen) >= 2 and main and not js.get("CurrentChoices"):
            cards: dict[int, int] = {}
            for x in main:
                cards[int(x["cardId"])] = cards.get(int(x["cardId"]), 0) + int(x.get("quantity") or 1)
            return {"course": str(c.get("CourseId") or ""), "chosen": chosen, "deck": cards}
    return None


def jump_in_steps(text: str):
    """In log order: ("result", deck) for a finished Jump In! deck, ("leave", None) for leaving
    the screen."""
    for line in text.splitlines():
        if any(m in line for m in _LEAVE):
            yield "leave", None
        elif (r := jump_in_result(line)) is not None:
            yield "result", r


class LiveJumpIn:
    """The packets on offer during a Jump In!, from `cardwright-reader --jump-in --watch`.
    Started when the log shows an offer (joining the event), it follows the client's memory
    (read-only) and reports each change, so the second offer, which is not logged, shows at once.
    It ends by itself once both packets are picked. The page only reads the latest state."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.changed = threading.Condition(self.lock)  # the page waits on it for the next change
        self.version = 0
        self.running = False
        self.events: list[dict] = []
        self.error: str | None = None
        self.check: str | None = None
        self.proc: subprocess.Popen | None = None
        # after both picks: the two packets and the deck, until the screen changes; once per run
        self.result: dict | None = None
        self.shown: set[str] = set()

    def _bump(self) -> None:  # with the lock held
        self.version += 1
        self.changed.notify_all()

    def show_result(self, result: dict) -> None:
        with self.lock:
            if result["course"] in self.shown or self.result == result:
                return
            self.result = result
            self._bump()

    def leave(self) -> None:
        """The screen changed: the picks' result has been seen."""
        with self.lock:
            if self.result is None:
                return
            self.shown.add(self.result["course"])
            self.result = None
            self._bump()

    def poke(self) -> None:
        """The collection changed: the page asks again (the counts in the result)."""
        with self.lock:
            if self.result is not None:
                self._bump()

    def follow(self, text: str) -> None:
        for kind, r in jump_in_steps(text):
            self.show_result(r) if kind == "result" else self.leave()

    def stop(self) -> None:
        """Stop the reader (Cardwright is quitting): it must not outlive the app."""
        proc = self.proc
        if proc is not None and proc.poll() is None:
            proc.terminate()

    def start(self, why: str) -> None:
        with self.lock:
            if self.running:
                return
            self.running = True
            self.result = None  # a new run
        print(f"[jump in] {why}: following the offer", flush=True)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        from .sources.memory import DEFAULT_EXE
        global _version
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen([str(DEFAULT_EXE), "--process", "MTGA.exe", "--jump-in", "--watch",
                                     "--parent", str(os.getpid())],
                                    stdout=subprocess.PIPE, text=True, creationflags=flags)
            self.proc = proc
            for line in proc.stdout:
                try:
                    data = json.loads(line)
                except ValueError:
                    continue
                with self.lock:
                    if data.get("ok"):
                        self.events, self.error, self.check = data.get("events") or [], None, None
                    else:
                        self.error, self.check = data.get("error") or "the reader failed", data.get("failed_check")
                    self.version += 1
                    self.changed.notify_all()
                with _lock:
                    _version += 1
            proc.wait()
        except OSError as e:
            with self.lock:
                self.error, self.check = str(e), "reader_missing"
        finally:
            with self.lock:
                self.running = False
                self.version += 1
                self.changed.notify_all()
            print("[jump in] stopped following the offer", flush=True)

    def picked(self) -> None:
        """The log shows both packets picked: nothing is on offer any more."""
        with self.lock:
            for e in self.events:
                e["offered"] = []
            self.version += 1
            self.changed.notify_all()

    def wait(self, seen: int, timeout: float = 25) -> None:
        """Return when the state is newer than version `seen` (or after `timeout`)."""
        with self.lock:
            self.changed.wait_for(lambda: self.version != seen, timeout)

    def state(self) -> dict:
        with self.lock:
            return {"events": [dict(e) for e in self.events], "error": self.error, "check": self.check,
                    "watching": self.running, "version": self.version, "result": self.result}


LIVE = LiveJumpIn()
atexit.register(LIVE.stop)
# EventGetCoursesV2 / EventClaimPrize: a Jump In! run's packets, card pool or prize reached the log
RELOAD_MARKERS = ("DeckUpsertDeck", "DeckDeleteDeck", "DeckSummaries", "DecksInternal", "InventoryInfo", "StartHook",
                  "EventGetCoursesV2", "EventClaimPrize", '"CollationId"',  # a pack's set
                  "PeriodicRewardsGetStatus")  # daily and weekly wins, after each match
_SCENE = re.compile(r'"fromSceneName"\s*:\s*"([^"]*)"\s*,\s*"toSceneName"\s*:\s*"([^"]*)"')
# the deck views: the deck list, the deck builder and the collection (Arena's DeckBuilder too).
# Crafts made between entering them and going elsewhere are one visit.
DECK_VIEWS = {"DeckListViewer", "DeckBuilder"}


def _pending_offer(log: Path) -> bool:
    """Whether the log's last word on a Jump In! course is an offer (packets still to pick)."""
    try:
        data = log.read_bytes()
    except OSError:
        return False
    i = data.rfind(b"CurrentChoices")
    return i >= 0 and _OFFER.match(data[i:i + 40].decode("utf-8", "replace")) is not None


class Watcher(threading.Thread):
    """Follows Player.log. A new log file means Arena was started (noted, nothing more); a
    StartHook line means a login, which starts the session scan at once, tried every RETRY
    seconds until the collection can be read. Leaving the pack view, deck builder or store runs a
    quiet scan. Every step is printed, so the console shows if, when and why a scan failed."""
    RETRY = 5
    AGAIN = (2, 3, 5, 10)  # a failed quiet scan is tried again after this many seconds each
    REPEAT = 60  # Arena writes several StartHook lines per login: one session scan covers them

    def __init__(self, auto_scan: bool):
        super().__init__(daemon=True)
        self.auto = auto_scan
        self.offset: int | None = None
        self.file_id: tuple | None = None
        self.session_pending = False
        self.attempts = 0
        self.next_try = 0.0
        self.scanned = -1e9  # when the last session scan passed
        self.visit: str | None = None  # the current stay in the deck views (DECK_VIEWS)
        self.visits = 0
        self.at_start = False  # the one try when Cardwright starts with the stored scan older than Arena's session

        self.again: tuple | None = None  # a quiet scan that failed: (trigger, its options, tries, when next)

    def quiet_scan(self, trigger: str, tries: int = 0, **opts) -> None:
        """A quiet scan. The collection cannot always be read for a moment (between matches, say), so
        a failed one is tried again (AGAIN) until a match starts; the login after it scans anyway."""
        ok, check = scan(trigger, quiet=True, **opts)
        if ok or check == "process_running" or tries >= len(self.AGAIN):
            self.again = None
        else:
            self.again = (trigger, opts, tries + 1, time.monotonic() + self.AGAIN[tries])

    def new_visit(self) -> str:
        self.visits += 1
        return f"{datetime.now(timezone.utc).isoformat()} #{self.visits}"

    def run(self) -> None:
        while True:
            try:
                self.tick()
            except Exception as e:  # keep watching; the page shows source errors itself
                print(f"[watcher] {type(e).__name__}: {e}", flush=True)
            time.sleep(1)

    def start_session(self, why: str) -> None:
        if not self.auto:
            print(f"[arena] {why}", flush=True)
            return
        if self.session_pending and self.next_try != float("inf"):
            return  # already trying
        if time.monotonic() - self.scanned < self.REPEAT:
            return  # the same login, already scanned
        print(f"[arena] {why}: scanning", flush=True)
        self.session_pending, self.attempts, self.next_try = True, 0, 0.0

    def tick(self) -> None:
        if not wsmod.USE_ARENA:
            return
        log = wsmod.ARENA_LOGS / "Player.log"
        if not log.is_file():
            return
        st = log.stat()
        file_id = (st.st_ino, st.st_ctime_ns)
        if self.offset is None:  # start: catch up on a session the stored scan predates
            self.offset, self.file_id = st.st_size, file_id
            if self.auto and _pending_offer(log):  # Cardwright started during the packet choice
                LIVE.start("Jump In! offer pending in the log")
            try:  # or right after it: the picks' result, unless the screen has changed since
                LIVE.follow(log.read_bytes().decode("utf-8", "replace"))
            except OSError:
                pass
            ws = workspace()
            checked = datetime.fromisoformat(ws.checked_at) if ws.checked_at else None
            if ws.log_started and (checked is None or checked < ws.log_started) and self.auto:
                # Arena may be running already (started first): try once now. Closed, or not logged in
                # yet: wait until it writes to its log before trying again
                print("[arena] the last scan is older than Arena's session: scanning if the game is running", flush=True)
                self.session_pending, self.next_try, self.at_start = True, 0.0, True
        elif file_id != self.file_id or st.st_size < self.offset:
            # Arena moves the old log to Player-prev.log and starts a new one when it launches
            self.offset, self.file_id = 0, file_id
            print("[arena] game launched (new Player.log): waiting for login", flush=True)
            self.session_pending, self.again = False, None
        if st.st_size > self.offset:
            with open(log, "rb") as f:
                f.seek(self.offset)
                chunk = f.read(st.st_size - self.offset)
            cut = chunk.rfind(b"\n") + 1  # whole lines only; the rest is read next time
            self.offset += cut
            text = chunk[:cut].decode("utf-8", "replace")
            if self.session_pending and self.next_try == float("inf"):
                # the client has been running a while: its collection is loaded
                self.session_pending = False
                self.start_session("game is running (Player.log changed) and the last scan is older than its session")
            if "StartHook" in text:
                self.start_session("logged in (StartHook)")
            if self.auto and _OFFER.search(text):
                LIVE.start("Jump In! offer in the log")
            if _PICKED.search(text):
                LIVE.picked()
            LIVE.follow(text)
            if any(m in text for m in RELOAD_MARKERS):
                reload()
            if self.auto:
                for scene, to in _SCENE.findall(text):
                    visit = None
                    if scene in DECK_VIEWS:
                        visit = self.visit = self.visit or self.new_visit()
                    if scene in CHECK_AFTER:
                        print(f"[arena] left {scene}: quiet scan", flush=True)
                        self.quiet_scan(scene, visit=visit)
                    self.visit = (visit or self.new_visit()) if to in DECK_VIEWS else None
                for marker in CHECK_ON:
                    if marker in text:
                        print(f"[arena] {marker[4:]}: quiet scan", flush=True)
                        self.quiet_scan(marker[4:])
                for source in dict.fromkeys(_SOURCE.findall(text)):
                    if source not in SOURCE_SKIP:
                        print(f"[arena] inventory change from {source}: quiet scan", flush=True)
                        self.quiet_scan(source)
            if text.rfind("MatchGameRoomStateType_Playing") > text.rfind("MatchGameRoomStateType_MatchCompleted"):
                self.again = None  # a match started
        if self.again and time.monotonic() >= self.again[3]:
            trigger, opts, tries, _ = self.again
            print(f"[scan {trigger}] trying again ({tries} of {len(self.AGAIN)})", flush=True)
            self.quiet_scan(trigger, tries, **opts)
        if self.session_pending and time.monotonic() >= self.next_try:
            self.attempts += 1
            print(f"[scan session] attempt {self.attempts}", flush=True)
            ok, check = scan("session")
            if ok:
                self.again = None
                self.session_pending, self.scanned, self.at_start = False, time.monotonic(), False
                threading.Thread(target=_refresh_packets, daemon=True).start()  # Arena may have new packets
            elif check == "process_running":
                self.session_pending = self.at_start = False
                print("[scan session] the game is not running: waiting for it to start", flush=True)
            elif self.at_start:  # running but not ready (the login screen, say): wait for its log
                self.at_start, self.next_try = False, float("inf")
                print("[scan session] the game is not ready yet: waiting for it to write to its log", flush=True)
            else:
                self.next_try = time.monotonic() + self.RETRY
                print(f"[scan session] not ready yet: trying again in {self.RETRY} s", flush=True)


def _csv(q: dict, key: str) -> set[str] | None:
    if key not in q:
        return None
    return {v for v in q[key][0].split(",") if v}


def _float(q: dict, key: str, least: float = 1.0) -> float | None:
    try:
        return max(least, float(q[key][0]))
    except (KeyError, ValueError):
        return None


class Handler(BaseHTTPRequestHandler):
    server_version = "Cardwright"

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("127.0.0.1", "localhost", HOST)

    def _setup(self, action: str):
        if action == "arena":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                folder = json.loads(self.rfile.read(min(n, 10_000)))["folder"]
                if not isinstance(folder, str):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self._json({"error": "expected {\"folder\": path}"}, 400)
            found = arena.install_folder(folder.strip().strip('"')) if folder.strip() else None
            if not found:
                return self._json({"error": "MTG Arena was not found there. Choose MTGA.exe in the folder MTG Arena is installed in."}, 400)
            use_arena(arena.Found(found, "chosen"))
            return self._json(setup_state())
        if action == "browse":
            return self._json({"path": browse_exe()})
        if action == "open-extension-folder":
            open_folder(paths.EXTENSION)
            return self._json({"ok": True})
        if action == "cache":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(n, 10_000)))
                limit, gb = body["limit"], float(body["gb"])
                if not isinstance(limit, bool) or not 0.1 <= gb <= 10_000:
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self._json({"error": "The limit must be a number of GB from 0.1 to 10000."}, 400)
            settings.save(wsmod.DATA, image_cache_limit=limit, image_cache_gb=gb)
            cache()._evict()  # a lower limit takes effect now
            return self._json(setup_state())
        if action == "updates":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(n, 1000)))
                if "dismiss" in body:  # "Not now" in the pop-up: no pop-up again for this version
                    if not isinstance(body["dismiss"], str) or not re.fullmatch(r"\d+(\.\d+)*", body["dismiss"]):
                        raise ValueError
                    settings.save(wsmod.DATA, update_dismissed=body["dismiss"])
                    return self._json(setup_state())
                on = body["enabled"]
                if not isinstance(on, bool):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self._json({"error": "expected {\"enabled\": true or false} or {\"dismiss\": version}"}, 400)
            settings.save(wsmod.DATA, check_updates=on)
            if on:
                updates.check(force=True)
            return self._json(setup_state())
        if action == "done":
            settings.save(wsmod.DATA, setup_done=True)
            return self._json(setup_state())
        return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

    def _cors(self) -> None:
        """Let the browser extension read /api/cards even where its host permission is not
        granted (the browser then asks first with OPTIONS). Only extension origins get this."""
        origin = self.headers.get("Origin") or ""
        if urlparse(self.path).path in ("/api/cards", "/api/hello") and origin.startswith(EXTENSION_ORIGINS):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def do_OPTIONS(self):
        origin = self.headers.get("Origin") or ""
        if not self._host_ok() or urlparse(self.path).path != "/api/cards" or not origin.startswith(EXTENSION_ORIGINS):
            print(f"[extension] refused a permission check from {origin or 'no origin'}", flush=True)
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
        print(f"[extension] permission check (preflight) from {origin}: allowed", flush=True)
        self.send_response(HTTPStatus.NO_CONTENT)
        self._cors()
        self.send_header("Access-Control-Allow-Methods", "POST")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Cardwright")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send(self, status: int, body: bytes, ctype: str, cacheable: bool = False, csp: str | None = None) -> None:
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if cacheable else "no-store")
        if csp:
            self.send_header("Content-Security-Policy", csp)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status: int = 200) -> None:
        self._send(status, json.dumps(obj).encode(), "application/json; charset=utf-8")

    def _guarded(self, handle) -> None:
        """An unexpected error answers 500 with its message (the page shows it, ground rule 5)
        and goes to the log with its traceback, instead of a dropped connection."""
        try:
            handle()
        except ConnectionError:  # the page went away (a cancelled request)
            pass
        except Exception as e:
            import traceback
            print(f"[server] {self.command} {urlparse(self.path).path} failed:", flush=True)
            traceback.print_exc()
            try:
                self._json({"error": f"Cardwright hit an unexpected error ({type(e).__name__}: {e})."}, 500)
            except OSError:
                pass

    def do_GET(self):
        self._guarded(self._get)

    def do_POST(self):
        self._guarded(self._post)

    def _get(self):
        if not self._host_ok():
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if url.path == "/api/setup":
            return self._json(setup_state())
        if url.path == "/api/update":  # an update being installed: the page shows its progress
            return self._json(updater.state())
        if url.path == "/extension/cardwright-edhrec.xpi":  # Firefox offers to install it
            xpi = paths.signed_xpi()
            if not xpi:
                return self._send(HTTPStatus.NOT_FOUND, b"no signed extension", "text/plain")
            return self._send(200, xpi.read_bytes(), "application/x-xpinstall")
        if url.path == "/api/hello":  # lets the extension tell Cardwright from another program on a port
            return self._json({"app": "cardwright", "home": _home_id()})
        if url.path in ("/icon.svg", "/favicon.ico"):  # the same card icon as the tray and the extension
            return self._send(200, (WEB / "icon.svg").read_bytes(), "image/svg+xml", cacheable=True)
        if url.path in MANA:  # fixed list, no path joining from the request
            return self._send(200, (WEB / "mana" / MANA[url.path]).read_bytes(), "image/svg+xml")
        ws = workspace()
        if url.path == "/api/version":
            return self._json({"version": _version})
        if url.path == "/api/jumpin/live":  # the offer being followed (no memory read here)
            if ws.card_db is None:
                return self._json({"error": "card database not loaded", "events": []}, 409)
            q = parse_qs(url.query)
            if "since" in q:  # wait for the next change instead of asking again and again
                LIVE.wait(int(q["since"][0]))
            live = LIVE.state()
            one, exact = q.get("one", ["0"])[0] == "1", q.get("exact", ["0"])[0] == "1"
            out = ws.jump_in_offer(live["events"], one_copy=one, exact=exact)
            result = ws.jump_in_result(live["result"], one_copy=one, exact=exact) if live["result"] else None
            return self._json({**out, "error": live["error"], "check": live["check"], "watching": live["watching"],
                               "version": live["version"], "result": result})
        if url.path == "/api/jumpin":
            if ws.card_db is None:
                return self._json({"error": "card database not loaded", "sources": ws.sources()}, 409)
            q = parse_qs(url.query)
            return self._json(ws.jump_in(one_copy=q.get("one", ["0"])[0] == "1", exact=q.get("exact", ["0"])[0] == "1"))
        if url.path == "/api/history":
            if ws.card_db is None:
                return self._json({"error": "card database not loaded", "sources": ws.sources()}, 409)
            q = parse_qs(url.query)
            num = lambda k: int(q[k][0]) if q.get(k, [""])[0].isdigit() else None
            return self._json(ws.history(formats=_csv(q, "formats"), precons=q.get("precons", ["0"])[0] == "1",
                                         offset=num("offset") or 0, limit=num("limit")))
        m = re.fullmatch(r"/api/seticon/set/([A-Za-z0-9]{2,6})", url.path)
        if m:
            try:
                return self._send(200, cache().set_icon(m.group(1)), "image/svg+xml",
                                  cacheable=True, csp="default-src 'none'; style-src 'unsafe-inline'")
            except ImageError as e:
                return self._send(HTTPStatus.BAD_GATEWAY, str(e).encode(), "text/plain")
        if url.path == "/api/card/named":
            if ws.card_db is None:
                return self._send(HTTPStatus.CONFLICT, b"Arena's card data is not loaded", "text/plain")
            q = parse_qs(url.query)
            name, code = q.get("name", [""])[0], q.get("set", [None])[0] or None
            grp = ws.printing(name, code)
            if grp is None:
                return self._send(HTTPStatus.NOT_FOUND, b"Not in Arena's card data", "text/plain")
            try:
                return self._send(200, cache().image(grp, ws.card_db.by_id[grp].name), "image/jpeg", cacheable=True)
            except ImageError as e:
                return self._send(HTTPStatus.BAD_GATEWAY, e.reason.encode(), "text/plain")
        m = re.fullmatch(r"/api/(card|seticon)/(\d+)", url.path)
        if m:
            grp = int(m.group(2))
            card = ws.card_db.by_id.get(grp) if ws.card_db else None
            if card is None:
                return self._send(HTTPStatus.NOT_FOUND, b"Not in Arena's card data", "text/plain")
            try:
                if m.group(1) == "card":
                    depth = parse_qs(url.query).get("style", [""])[0] == "DA"  # depth art (see images.depth_art)
                    try:
                        return self._send(200, cache().image(grp, card.name, (card.set_code, card.collector_number), depth),
                                          "image/jpeg", cacheable=True)
                    except ImageError as e:  # the reason, for the note shown in the picture's place
                        return self._send(HTTPStatus.BAD_GATEWAY, e.reason.encode(), "text/plain")
                info = cache().card(grp, card.name, (card.set_code, card.collector_number))
                return self._send(200, cache().set_icon(info.get("set") or card.set_code), "image/svg+xml",
                                  cacheable=True, csp="default-src 'none'; style-src 'unsafe-inline'")
            except ImageError as e:
                return self._send(HTTPStatus.BAD_GATEWAY, str(e).encode(), "text/plain")
        if url.path == "/api/state":
            body = {"sources": ws.sources(), "ready": ws.ready, "wins": ws.wins(), "vault": ws.vault(), "wc_track": ws.wc_track()}
            if ws.ready:
                body |= {"formats": ws.formats(), "decks": ws.decks(), "wildcards": ws.scan.wildcards}
            return self._json(body)
        if url.path == "/api/wishlist":
            if not ws.ready:
                return self._json({"error": "data sources not ready", "sources": ws.sources()}, 409)
            q = parse_qs(url.query)
            return self._json(ws.wishlist(
                formats=_csv(q, "formats"),
                precons=q.get("precons", ["0"])[0] == "1",
                rarities=_csv(q, "rarity"),
                focus=q.get("deck", [None])[0] or None,
                not_sold=_csv(q, "notsold"),
                craft_only=q.get("craftonly", ["0"])[0] == "1",
            ))
        if url.path == "/api/calibrate/questions":
            q = parse_qs(url.query)
            try:
                center = json.loads(q["center"][0]) if "center" in q else None
                center = {k: float(v) for k, v in center.items() if k in calibrate.defaults() and float(v) > 0} if center else None
            except (ValueError, TypeError, AttributeError):
                center = None
            return self._json(calibrate.questions(center=center, ladders=q.get("ladders", ["1"])[0] != "0"))
        if url.path == "/api/boosters":
            if not ws.ready:
                return self._json({"error": "data sources not ready", "sources": ws.sources()}, 409)
            q = parse_qs(url.query)
            weights = {}
            for part in _csv(q, "weights") or ():
                k, _, v = part.partition(":")
                try:
                    weights[k] = max(0.0, float(v))
                except ValueError:
                    pass
            return self._json(ws.boosters(
                formats=_csv(q, "formats"),
                precons=q.get("precons", ["0"])[0] == "1",
                focus=q.get("deck", [None])[0] or None,
                off=_csv(q, "off"),
                weights=weights or None,
                plain=q.get("mode", ["weighted"])[0] == "count",
                exclusive=_float(q, "exclusive"),
                new_bonus=_float(q, "new", 0.0),
                odds=_float(q, "odds", 0.05),
                decks_bonus=_float(q, "decks", 0.0),
            ))
        self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

    def _origin_ok(self, path: str) -> bool:
        """POSTs come from Cardwright's own page, or from the browser extension for /api/cards.
        A web page (EDHREC included) can never call the API itself."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        port = self.server.server_address[1]
        if origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://{HOST}:{port}"):
            return True
        return path == "/api/cards" and origin.startswith(EXTENSION_ORIGINS)

    def _post(self):
        path = urlparse(self.path).path
        if not self._host_ok() or self.headers.get("X-Cardwright") != "1" or not self._origin_ok(path):
            if path == "/api/cards":
                print(f"[extension] refused a request from {self.headers.get('Origin') or 'no origin'}", flush=True)
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
        global _version
        if path.startswith("/api/setup/"):
            return self._setup(path.removeprefix("/api/setup/"))
        if path == "/api/update/install":  # "Update" in the pop-up or Options
            return self._json(updater.start())
        if path == "/api/support/report":  # "Report a bug" in Options: a zip the player saves and sends
            try:
                n = int(self.headers.get("Content-Length") or 0)
                text = str(json.loads(self.rfile.read(min(n, 100_000)) or b"{}").get("description") or "")
            except ValueError:
                return self._send(HTTPStatus.BAD_REQUEST, b"bad request", "text/plain")
            body = workspace().bug_report(text[:20_000])
            name = f"cardwright-report-{datetime.now().strftime('%Y-%m-%d-%H%M')}.zip"
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/calibrate/fit":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                answers = json.loads(self.rfile.read(min(n, 5_000_000)))["answers"]
                if not isinstance(answers, list) or len(answers) > 2000:
                    raise ValueError
                return self._json(calibrate.fit(answers))
            except (ValueError, KeyError, TypeError) as e:
                return self._json({"error": f"expected {{\"answers\": [...]}}: {e}"}, 400)
        if path == "/api/cards":
            ws = workspace()
            if ws.card_db is None or ws.scan is None:
                err = ws.errors.get("card_db") or ws.errors.get("scan") or "not ready"
                print(f"[extension] asked, but Cardwright is not ready: {err}", flush=True)
                return self._json({"error": err}, 409)
            try:
                n = int(self.headers.get("Content-Length") or 0)
                names = json.loads(self.rfile.read(min(n, 1_000_000)))["names"]
                if not isinstance(names, list) or len(names) > 5000 or not all(isinstance(x, str) for x in names):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self._json({"error": "expected {\"names\": [card names]}"}, 400)
            answer = ws.card_status(names)
            if not names:  # the settings page checks every few seconds: say so only on first contact
                global _ext_seen
                if time.monotonic() - _ext_seen > 30:
                    print("[extension] connected (settings page check)", flush=True)
                _ext_seen = time.monotonic()
            else:
                c = Counter(i["status"] for i in answer["cards"].values())
                banned = sum(i["banned"] for i in answer["cards"].values())
                print(f"[extension] asked about {len(names)} cards: {c['owned']} owned, {c['missing']} not owned, "
                      f"{c['absent']} not on Arena, {banned} banned in Brawl", flush=True)
            return self._json(answer)
        if path == "/api/reload":
            reload()
            return self._json({"ok": True})
        if path == "/api/jumpin/refresh":  # "Check now" in the Jump In! tab
            ws = workspace()
            if ws.card_db is None:
                return self._json({"error": "card database not loaded"}, 409)
            data = ws.refresh_packets(force=True)
            return self._json({"ok": not data.get("error"), "error": data.get("error")})
        if path == "/api/scan":
            try:
                with _work:
                    changed = workspace().scan_now("manual")
                with _lock:
                    _version += 1
            except ReaderError as e:
                return self._json({"ok": False, "check": e.check, "error": str(e)}, 502)
            return self._json({"ok": True, "changed": changed})
        self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")


PORT_TRIES = 20  # taken port: try the next ones (the extension searches the same range)
YELLOW, RED = "33", "31"


def _color(text: str, code: str) -> str:
    """ANSI colour in the console (turned on for Windows consoles first)."""
    if sys.platform == "win32":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            h = k.GetStdHandle(-11)
            mode = ctypes.c_uint32()
            if k.GetConsoleMode(h, ctypes.byref(mode)):
                k.SetConsoleMode(h, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
        except Exception:
            pass
    return f"\033[{code}m{text}\033[0m" if sys.stdout.isatty() else text


class Server(ThreadingHTTPServer):
    # Python sets SO_REUSEADDR, which on Windows lets two programs bind the same port (this is
    # how Cardwright and AnkiConnect both "started" on 8765). Refuse a port that is taken.
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        if sys.platform == "win32":
            import socket
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def setup_state() -> dict:
    conf = settings.load(wsmod.DATA)
    xpi = paths.signed_xpi()
    raw = wsmod.ARENA_RAW
    return {
        "arena": {"ok": raw is not None, "folder": str(raw.parents[2]) if raw else None,
                  "source": conf.get("arena_source") if raw else None},
        "extension": {"xpi": xpi.name if xpi else None, "folder": str(paths.EXTENSION),
                      # newest version on offer: the signed .xpi (Firefox), the folder (Chrome, Edge)
                      "latest": (re.search(r"-(\d+(?:\.\d+)*)\.xpi$", xpi.name) or [None, None])[1] if xpi else None,
                      "folder_version": _folder_version()},
        "cache": {"limit": bool(conf["image_cache_limit"]), "gb": conf["image_cache_gb"], "used": cache().size()},
        "updates": updates.status(bool(conf["check_updates"]), conf.get("update_dismissed")),
        "done": bool(conf.get("setup_done")),
    }


def _folder_version() -> str | None:
    try:
        return json.loads((paths.EXTENSION / "manifest.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return None


def use_arena(found: "arena.Found") -> None:
    """Use this install of MTG Arena from now on, and remember it."""
    wsmod.ARENA_RAW = found.raw
    if found.source != "settings":
        settings.save(wsmod.DATA, arena_folder=str(found.folder), arena_source=found.source)
        print(f"[setup] MTG Arena ({found.source}): {found.folder}", flush=True)
    reload()


_browse_lock = threading.Lock()


def browse_exe() -> str | None:
    """The Windows file picker for MTGA.exe, in front of other windows; None if cancelled."""
    if not _browse_lock.acquire(blocking=False):
        return None  # one picker at a time
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            path = filedialog.askopenfilename(parent=root, title="Choose MTGA.exe",
                                              filetypes=[("MTG Arena", "MTGA.exe"), ("Programs", "*.exe")])
            return str(Path(path)) if path else None
        finally:
            root.destroy()
    finally:
        _browse_lock.release()


def open_folder(folder: Path) -> None:
    import os
    if sys.platform == "win32" and folder.is_dir():
        os.startfile(folder)  # noqa: S606 (a folder of the app, opened in Explorer)


def bind(host: str, wanted: int) -> "Server | None":
    """The server on the first free port from `wanted` on, or None if PORT_TRIES are all taken."""
    for port in range(wanted, min(wanted + PORT_TRIES, 65536)):
        try:
            return Server((host, port), Handler)
        except OSError:
            continue
    return None


def _arg(argv: list[str], name: str) -> str | None:
    if name in argv and argv.index(name) + 1 < len(argv):
        return argv[argv.index(name) + 1]
    return None


def _log_to_file() -> Path:
    """Without a console (the packaged app with its tray icon) the log goes to data/cardwright.log;
    the one from the previous start is kept as cardwright.prev.log."""
    wsmod.DATA.mkdir(parents=True, exist_ok=True)
    log = wsmod.DATA / "cardwright.log"
    if log.exists():
        log.replace(wsmod.DATA / "cardwright.prev.log")
    f = open(log, "w", encoding="utf-8", buffering=1)  # noqa: SIM115 (open for the app's lifetime)
    sys.stdout = sys.stderr = f
    return log


def _home_id() -> str:
    """Tells copies of Cardwright apart by their data folder (a hash, not the path)."""
    import hashlib
    return hashlib.sha256(str(wsmod.DATA.resolve()).lower().encode()).hexdigest()[:12]


def _running_elsewhere(host: str, wanted: int) -> str | None:
    """The address of this Cardwright (same data folder) if it already runs, on the saved port or
    the ones after it. Another copy, such as a development one, does not count."""
    import urllib.request
    for port in range(wanted, min(wanted + PORT_TRIES, 65536)):
        try:
            with urllib.request.urlopen(f"http://{host}:{port}/api/hello", timeout=0.5) as r:
                hello = json.loads(r.read())
                if hello.get("app") == "cardwright" and hello.get("home") == _home_id():
                    return f"http://{host}:{port}/"
        except (OSError, ValueError):
            continue
    return None


def _refresh_packets() -> None:
    """Jump In! packet lists at launch and after each login scan: read only when Arena names
    packets the lists lack or a list is incomplete (at once when new, then daily)."""
    try:
        ws = workspace()
        if ws.card_db is not None:
            data = ws.refresh_packets()
            if data and data.get("error"):
                print(_color(f"[jump in] packet lists not read: {data['error']}", YELLOW), flush=True)
    except Exception as e:  # never stop the app over this
        print(_color(f"[jump in] packet lists not read: {e}", YELLOW), flush=True)


def _refresh_drop_rates() -> None:
    """Mythic rates at launch: Wizards' page is read only when a set on sale has no stored rate."""
    global _version
    try:
        ws = workspace()
        before = ws.mythic_rates()
        data = ws.refresh_drop_rates()
        if data and data.get("error"):
            print(_color(f"[boosters] mythic rates not read: {data['error']}", YELLOW), flush=True)
        if ws.mythic_rates() != before:
            with _lock:
                _version += 1  # the ranking changed: the page reloads
    except Exception as e:  # never stop the app over this
        print(_color(f"[boosters] mythic rates not read: {e}", YELLOW), flush=True)


def main(argv: list[str]) -> None:
    global HOST, PORT
    # the packaged app runs in the tray without a console; --no-tray / --tray override
    use_tray = sys.platform == "win32" and "--no-tray" not in argv and (paths.FROZEN or "--tray" in argv)
    log = None

    def fail(text: str) -> None:
        print(f"Cardwright: {text}", flush=True)
        if use_tray:
            from .tray import message_box
            message_box(text)
        sys.exit(1)

    try:
        conf = settings.load(wsmod.DATA)
        HOST, PORT = settings.check_address(_arg(argv, "--host") or conf["host"],
                                            int(_arg(argv, "--port") or conf["port"]))
    except (settings.SettingsError, ValueError) as e:
        fail(str(e))
    wanted = PORT
    if use_tray:  # started again: show the one that runs instead of starting a second
        other = _running_elsewhere(HOST, wanted)
        if other:
            if "--no-browser" not in argv:
                webbrowser.open(other)
            return
        log = _log_to_file()  # only now: the log of a running copy is never touched
    server = bind(HOST, wanted)
    if server is None:
        fail(_color(f"ports {wanted} to {wanted + PORT_TRIES - 1} on {HOST} are all in use by other programs. "
                    f"Choose another port in {wsmod.DATA / 'settings.json'} (or start with --port <number>).", RED))
    PORT = server.server_address[1]
    if PORT != wanted:
        print(_color(f"Warning: {HOST}:{wanted} is in use by another program, so Cardwright uses {HOST}:{PORT} "
                     f"this time. The EDHREC extension finds it on its own. To keep a fixed port, change it in "
                     f"{wsmod.DATA / 'settings.json'}.", YELLOW), flush=True)
    found = arena.locate(conf.get("arena_folder"))
    if found:
        wsmod.ARENA_RAW = found.raw
        if found.source != "settings":
            settings.save(wsmod.DATA, arena_folder=str(found.folder), arena_source=found.source)
            print(f"[setup] found MTG Arena ({found.source}): {found.folder}", flush=True)
    else:
        print(_color("[setup] MTG Arena was not found: the app asks for the path to MTGA.exe", YELLOW), flush=True)
    url = f"http://{HOST}:{PORT}/"
    auto = "--no-auto-scan" not in argv
    print(f"Cardwright on {url} ({'Quit in the tray icon\'s menu' if use_tray else 'Ctrl+C'} to stop); "
          f"automatic scans {'on' if auto else 'off'}", flush=True)
    Watcher(auto).start()
    threading.Thread(target=_refresh_packets, daemon=True).start()
    threading.Thread(target=_refresh_drop_rates, daemon=True).start()
    if settings.load(wsmod.DATA)["check_updates"]:
        threading.Thread(target=updates.check, daemon=True).start()
    if paths.FROZEN:  # what the last update replaced
        threading.Thread(target=updater.clean_up, daemon=True).start()
    if "--no-browser" not in argv:
        webbrowser.open(url)
    def stop_serving() -> None:  # the updater's restart: let go of the port, then end
        LIVE.stop()
        server.shutdown()
        server.server_close()
    updater.stop_app = stop_serving
    updater.args = list(argv)
    if not use_tray:
        updater.exit_app = lambda: None  # serve_forever has returned: main ends by itself
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return
    from .tray import Tray
    threading.Thread(target=server.serve_forever, daemon=True).start()
    last_open = [0.0]

    def open_app() -> None:  # a double click also sends single clicks: open once
        if time.monotonic() - last_open[0] > 1.5:
            last_open[0] = time.monotonic()
            webbrowser.open(url)

    def show_log() -> None:
        import os
        os.startfile(log)  # noqa: S606 (the app's own log, in Notepad or the user's text editor)

    def quit_app() -> None:
        print("Quit from the tray", flush=True)
        LIVE.stop()
        server.shutdown()

    icon = (Path(getattr(sys, "_MEIPASS", "")) if paths.FROZEN else paths.APP_DIR / "packaging") / "cardwright.ico"
    tray = Tray(f"Cardwright ({HOST}:{PORT})", icon, open_app, show_log, quit_app)
    updater.exit_app = tray.close
    tray.run()


if __name__ == "__main__":
    main(sys.argv[1:])
