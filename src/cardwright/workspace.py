"""Everything the UI shows, loaded from the current data sources.

Each source is loaded independently and keeps its own error: the UI shows an error for a
missing or failed source instead of numbers (ground rule 5).
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .carddb import CardDB, CardDBError, find_card_db
from .core.needs import deck_needs, owned_by_name
from .core.wildcards import RARITY_KEY, craft_rarity, default_deck_filter, unfinished, wildcard_totals, wishlist
from .core.boosters import (DEFAULT_DECKS, DEFAULT_EXCLUSIVE, DEFAULT_NEW_BONUS, DEFAULT_ODDS, DEFAULT_WEIGHTS,
                             FALLBACK_MYTHIC, MYTHIC_PACK_PRICE, NO_MYTHIC_PACK, PACK_PRICE, build_pools, default_enabled, rank)
from .loc import Labels, load_labels
from .logparse import Deck, LogParseError, LogState, iter_messages, parse_files, read_lines
from .sources import drop_rates, jumpin_packets
from .sources.memory import MemorySnapshot, ReaderError, parse_output, run_reader
from .store import Store
from .core import cosmetics, dailywins, drafts, events, jumpin, wctrack
from .core import precons as precon_decks
from .redact import clean as redact
from .core.collations import FIXED as FIXED_COLLATIONS, GOLDEN, KNOWN as KNOWN_COLLATIONS
from .core.history import baseline, change, learn_collations, merged, record, split, track_of

BAN_FORMAT = "HistoricBrawl"  # Arena's Brawl (the user's format); its ban list marks cards on EDHREC
COMMANDER_BAN_FORMAT = "HistoricBrawlRanked"  # Ranked Brawl: cards that may not be the commander
QUIET_TRIGGERS = {"BoosterChamber", "DeckBuilder", "Store"}  # scans after leaving these views
EVENT_MESSAGES_MB = 5  # cleaned event replies kept for bug reports: the newest 5 MB (about 40 events)
HISTORY_MAX_BYTES = 1 << 30  # 1 GB: past it the oldest History entries go (years of heavy play away)
KEEP_SCANS = 5  # full scans kept: the newest is compared with the next; the rest are spares


def fingerprint(s: MemorySnapshot) -> tuple:
    """Everything a scan records that the user can gain or spend."""
    return (tuple(sorted(s.counts.items())), tuple(sorted(s.wildcards.items())), s.gold, s.gems,
            # a pack kind at 0 is the same as one not listed (Arena drops it later): not a change
            round(s.vault_progress, 3), tuple(sorted((b.get("collation_id"), b.get("count")) for b in s.boosters if b.get("count"))))

from .paths import APP_DIR

ROOT = APP_DIR  # the project folder, or the folder of Cardwright.exe
SAMPLES = ROOT.parent / "samples"  # development only: Arena-like files to run against instead of Arena's
DATA = ROOT / "data"  # the app's own data: cardwright.db and caches
PRECON_LOGS = DATA / "precons"  # a cleaned log excerpt for each new precon deck (to redo History)
SCANS = DATA / "scans"  # scan files from before the database; imported once


_REWARD_PART = re.compile(r"([\d,]+)\s+(Cards?|Gold|Gems|Mastery XP|XP)\b")
_UNIT_ORDER = ("Gems", "Gold", "Mastery XP", "XP", "Card")  # the major rewards first


def _sum_rewards(texts) -> str | None:
    """The rewards still to win, added up: "150 Gold, 100 Mastery XP, 5 Cards". None if nothing is left."""
    total: dict[str, int] = {}
    for text in texts:
        for amount, unit in _REWARD_PART.findall(text):
            unit = "Card" if unit.startswith("Card") else unit
            total[unit] = total.get(unit, 0) + int(amount.replace(",", ""))
    parts = [f"{total[u]:,} {u}{'s' if u == 'Card' and total[u] != 1 else ''}" for u in _UNIT_ORDER if u in total]
    return ", ".join(parts) or None


def _iso(t: datetime | None) -> str | None:
    return t.astimezone(timezone.utc).isoformat() if t else None


# Arena's own files, read-only. Tests (their made-up files) and development tools use SAMPLES
# instead (USE_ARENA = False). The running app never
# falls back to SAMPLES: without Arena's files it uses its own stored data or shows an error.
ARENA_LOGS = Path(os.environ.get("APPDATA", "")).parent / "LocalLow" / "Wizards Of The Coast" / "MTGA"
ARENA_RAW: Path | None = None  # set at start from settings.json or found (see arena.py)
NO_SCAN = "No collection found. Please start MTG Arena."  # shown as is: Cardwright scans by itself
NO_ARENA = "MTG Arena was not found"  # the page turns this into a banner linking to Options
USE_ARENA = True


def log_files() -> list[Path]:
    if USE_ARENA:
        return [p for p in (ARENA_LOGS / "Player.log", ARENA_LOGS / "Player-prev.log") if p.is_file()]
    return sorted(SAMPLES.glob("Player*.log"))


def _newest_within(messages: dict[str, dict], limit: int) -> dict[str, dict]:
    """The newest messages whose text adds up to at most `limit` characters."""
    kept, total = {}, 0
    for key, m in sorted(messages.items(), key=lambda kv: kv[1]["at"] or "", reverse=True):
        total += len(m["text"])
        if total > limit:
            break
        kept[key] = m
    return kept


def _currency_only(e: dict) -> bool:
    """A History entry with nothing but gold or gems. Vault progress comes from cards (and
    turns into wildcards), so a vault change is always shown."""
    return not (e.get("baseline") or e.get("error") or e.get("cards") or e.get("opened") or e.get("packs")
                or e.get("wildcards") or e.get("jump_in") or e.get("event") or e.get("cosmetics")
                or e.get("duplicates") or e.get("vault"))


def data_folder() -> Path | None:
    """Folder with Raw_CardDatabase_*.mtga and Raw_ClientLocalization_*.mtga (None: not found)."""
    return ARENA_RAW if USE_ARENA else SAMPLES


_store: Store | None = None


def store() -> Store:
    """The app's database, created on first use; scan files from before it are imported once."""
    global _store
    path = DATA / "cardwright.db"
    if _store is None or _store.path != path:
        _store = Store(path)
        if not _store.get("imported_scan_files") and SCANS.is_dir():
            found = []
            for p in SCANS.glob("scan-*.json"):
                try:
                    found.append((json.loads(p.read_text(encoding="utf-8"))["taken_at"], p))
                except (OSError, ValueError, KeyError):
                    continue
            for _, p in sorted(found):
                raw = p.read_text(encoding="utf-8")
                taken = datetime.fromtimestamp(json.loads(raw)["taken_at"], tz=timezone.utc)
                _store.add_scan(taken, "import", raw)
            _store.put("imported_scan_files", True)
    return _store


def newest_log(files: list[Path]) -> tuple[Path, datetime]:
    """The log whose first startup message is newest (each startup resends all decks)."""
    best: tuple[Path, datetime] | None = None
    for p in files:
        start = next((m for m in iter_messages(read_lines(p)) if m.name == "StartHook" and m.timestamp), None)
        if start and (best is None or start.timestamp > best[1]):
            best = (p, start.timestamp)
    if best is None:
        raise LogParseError(f"no Player log with a startup message among {[str(f) for f in files]}")
    return best


def _merge_crafts(entries: list[dict]) -> list[dict]:
    """Crafts of one visit to the deck views (a scan each time the deck builder is left), next to
    each other in History: one "Crafted N cards" entry, at the last one's time. Each card keeps
    the change it came with (`src`), so whether a deck needed it is judged as before."""
    def plain_craft(e: dict) -> bool:
        return bool(e.get("visit")) and (e.get("title") or "").startswith("Crafted ") and not any(
            e.get(k) for k in ("opened", "packs", "cosmetics", "jump_in", "event", "daily_win"))
    out: list[dict] = []
    for e in entries:
        last = out[-1] if out else None
        if last and plain_craft(last) and plain_craft(e) and last["visit"] == e["visit"]:
            src = lambda x: {"id": x.get("id"), "at": x["at"], "since": x.get("since")}
            cards = [{"src": c.get("src") or src(last), **c} for c in last["cards"]] + \
                    [{"src": src(e), **c} for c in e["cards"]]
            wc = dict(last.get("wildcards", {}))
            for r, n in e.get("wildcards", {}).items():
                wc[r] = wc.get(r, 0) + n
            n = sum(c["delta"] for c in cards if c["delta"] > 0)
            out[-1] = {**e, "cards": cards, "wildcards": {r: k for r, k in wc.items() if k},
                       "gold": last.get("gold", 0) + e.get("gold", 0), "gems": last.get("gems", 0) + e.get("gems", 0),
                       "vault": round(last.get("vault", 0) + e.get("vault", 0), 2),
                       "title": f"Crafted {n} card{'s' if n != 1 else ''}", "merged": merged(last, e)}
        else:
            out.append(e)
    return out


def _merge_packs(entries: list[dict]) -> list[dict]:
    """Packs bought or gained and opened right away: one "Opened N packs" entry, with the badges of
    getting them (packs, gold, gems). Only when the packs opened are exactly the ones just got,
    and History has nothing in between."""
    def got(e: dict) -> Counter | None:
        if not re.fullmatch(r"(Bought|Gained) \d+ packs?", e.get("title") or "") or any(
                e.get(k) for k in ("cards", "opened", "wildcards", "vault", "cosmetics", "jump_in", "event", "draft", "daily_win")):
            return None
        sets = Counter()
        for p in e.get("packs", []):
            sets[p["set"]] += p["delta"]
        return sets
    out: list[dict] = []
    for e in entries:
        if out and e.get("opened") and not e.get("packs") and re.fullmatch(r"Opened \d+ packs?", e.get("title") or ""):
            sets = Counter(b["set"] for b in e["opened"])
            if all(sets) and got(out[-1]) == sets:  # an unknown set proves nothing
                last = out.pop()
                e = {**e, "packs": last["packs"], "gold": last.get("gold", 0) + e.get("gold", 0),
                     "gems": last.get("gems", 0) + e.get("gems", 0), "merged": merged(last, e)}
        out.append(e)
    return out


@dataclass
class Workspace:
    card_db: CardDB | None = None
    log: LogState | None = None
    log_file: Path | None = None
    log_started: datetime | None = None
    scan: MemorySnapshot | None = None
    scan_id: int | None = None
    checked_at: str | None = None  # last scan of any kind, quiet ones included (not shown)
    scanned_at: str | None = None  # last scan the user sees: Scan now, new session, or a change
    decks_by_id: dict = field(default_factory=dict)  # from the app's database, synced from the log
    non_craftable: set = field(default_factory=set)
    non_collectible: set = field(default_factory=set)
    errors: dict[str, str] = field(default_factory=dict)
    labels: Labels = field(default_factory=Labels)
    notes: list[str] = field(default_factory=list)  # shown as warnings
    _names: tuple | None = None  # (scan id, NameIndex) for the EDHREC extension
    _alt_names: dict | None = None  # canonical name -> alternate printings, built on first use
    pools: dict | None = None  # booster pools, built on first use
    new_precons: list = field(default_factory=list)  # precon decks first seen at this load: scan now

    @classmethod
    def load(cls) -> "Workspace":
        ws = cls()
        try:
            if data_folder() is None:
                raise CardDBError(NO_ARENA)
            ws.card_db = CardDB(find_card_db(data_folder()))
        except CardDBError as e:
            ws.errors["card_db"] = str(e)
        db = store()
        try:
            ws.log_file, ws.log_started = newest_log(log_files())
            ws.log = parse_files(ws.log_file)
            # deck saves of the log before (Arena restarted since): History judges cards gained
            # then with the decks of that time (_decks_at)
            for p in log_files():
                if p != ws.log_file:
                    try:
                        older = [e for e in parse_files(p).deck_edits if e[0] and e[0] < ws.log_started]
                    except (LogParseError, OSError):
                        continue
                    ws.log.deck_edits = older + ws.log.deck_edits
            db.sync_decks(ws.log.decks, full=ws.log.start_hooks > 0)
            ws._learn_precons(db)
            db.put("non_craftable", sorted(ws.log.non_craftable))
            if ws.log.non_collectible:
                db.put("non_collectible", sorted(ws.log.non_collectible))
            if ws.log.format_bans:
                db.put("format_bans", ws.log.format_bans)
                db.put("format_commander_bans", ws.log.format_commander_bans)
            known = db.get("collations", {})
            new = dict(ws.log.collations)
            if ws.log.inventory:
                new.update({str(b["CollationId"]): b["SetCode"] for b in ws.log.inventory.boosters if b.get("SetCode")})
            if any(known.get(k) != v for k, v in new.items()):
                db.put("collations", {**known, **new})
            if ws.log.event_messages:  # for bug reports: support for new events
                kept = db.get("event_messages", {})
                if ws.log.event_messages.keys() - kept.keys():
                    kept.update(ws.log.event_messages)
                    db.put("event_messages", _newest_within(kept, EVENT_MESSAGES_MB * 1_000_000))
            if ws.log.cosmetic_snapshots:  # new styles, sleeves, ... (History): compared with what was known
                known = db.get("cosmetics_known")
                gains = db.get("cosmetic_gains", {})
                before = json.dumps(gains, sort_keys=True)
                now = cosmetics.learn(set(known) if known is not None else None, ws.log.cosmetic_snapshots,
                                      gains, ws.log.cosmetic_sources)
                if known is None or now != set(known) or json.dumps(gains, sort_keys=True) != before:
                    db.put("cosmetics_known", sorted(now))
                    db.put("cosmetic_gains", gains)
            if ws.log.event_claims:  # kept, like the runs: History is made from them every time
                claims = db.get("event_claims", {})
                claims.update({k: c.as_dict() for k, c in ws.log.event_claims.items()})
                db.put("event_claims", claims)
            if ws.log.periodic_points:  # daily win counts after each match (History names the wins)
                points = db.get("daily_points", {})
                new = {t: [n, r] for t, n, r in ws.log.periodic_points if t}
                if any(points.get(t) != v for t, v in new.items()):
                    db.put("daily_points", {**points, **new})
            if ws.log.jump_in:  # kept: Arena starts a new log at every launch
                runs = db.get("jump_in_runs", {})
                runs.update({k: r.as_dict() for k, r in ws.log.jump_in.items()})
                db.put("jump_in_runs", runs)
            if ws.log.drafts:  # the same for draft and sealed events (a run seen again keeps what it had)
                kept = db.get("draft_runs", {})
                for k, r in ws.log.drafts.items():
                    old, new = kept.get(k, {}), r.as_dict()
                    kept[k] = {**old, **{f: v for f, v in new.items() if v or f not in old}}
                db.put("draft_runs", kept)
            db.put("log_started", _iso(ws.log_started))
        except (LogParseError, OSError) as e:
            ws.errors["log"] = str(e)
            if db.decks():
                ws.notes.append("Arena's log could not be read; decks are the ones stored at the last read")
        ws.decks_by_id = db.decks()
        ws.non_craftable = set(db.get("non_craftable", []))
        ws.non_collectible = set(db.get("non_collectible", []))
        if ws.log_started is None and db.get("log_started"):
            ws.log_started = datetime.fromisoformat(db.get("log_started"))
        if ws.card_db is not None:
            ws._load_latest_scan()
        ws.labels = load_labels(data_folder()) if data_folder() else Labels()
        return ws

    def _learn_precons(self, db: Store) -> None:
        """Record precon decks not seen before (docs/plan-inventory-updates.md): their deck list,
        when, and a cleaned excerpt of the log; a deck list learned later fills a record in."""
        new, ids = precon_decks.new_precons(self.log.decks, db.get("precons_known"))
        grants = db.get("precon_grants", {})
        changed = False
        for g in grants.values():  # contents unknown when first seen, known now
            d = self.log.decks.get(g["deck_id"])
            if g.get("zones") is None and d is not None and d.zones is not None:
                g["zones"] = precon_decks.grant(d, g["seen_at"], None)["zones"]
                changed = True
        for d in new:
            now = datetime.now(timezone.utc)
            grants[d.deck_id] = precon_decks.grant(d, now.isoformat(), self._precon_excerpt(now))
            changed = True
        if changed:
            db.put("precon_grants", grants)
        if new or db.get("precons_known") is None:
            db.put("precons_known", sorted(ids))
        self.new_precons = new

    def _precon_excerpt(self, now: datetime) -> str | None:
        """The log from the last time the Store was opened (at most 2 MB), cleaned of ids and
        names, saved in data/precons/. Returns the file name; None if it could not be saved."""
        try:
            with open(self.log_file, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 8_000_000))
                text = f.read().decode("utf-8", "replace")
            i = text.rfind('"toSceneName":"Store"')
            text = text[i if i >= 0 else 0:][-2_000_000:]
            PRECON_LOGS.mkdir(parents=True, exist_ok=True)
            name = now.strftime("%Y-%m-%d-%H%M%S") + ".log"
            (PRECON_LOGS / name).write_text(redact(text), encoding="utf-8")
            return name
        except OSError:
            return None

    def _load_latest_scan(self) -> None:
        db = store()
        row = db.latest_scan()
        self.checked_at = db.get("checked_at")
        self.scanned_at = db.get("scanned_at") or row and row[1]
        if row is None:
            self.errors["scan"] = NO_SCAN
            return
        try:
            self.scan, self.scan_id = parse_output(row[3], self.card_db), row[0]
            self.errors.pop("scan", None)
        except ReaderError as e:
            self.errors["scan"] = f"stored scan {row[0]}: {e}"

    def scan_now(self, trigger: str = "manual", visit: str | None = None) -> bool:
        """Run the reader and store the result if every check passes and something changed.

        Returns whether the collection changed. Quiet scans (after leaving a view) that find no
        change stay secret: they update only checked_at, never the time the page shows.
        """
        if self.card_db is None:
            raise ReaderError("card_db", self.errors.get("card_db", "card database not loaded"))
        raw = run_reader()
        snap = parse_output(raw, self.card_db)  # raises on any failed check; nothing is stored
        db = store()
        changed = self.scan is None or fingerprint(snap) != fingerprint(self.scan)
        if changed:
            sid = db.add_scan(snap.taken_at, trigger, raw)
            taken = snap.taken_at.astimezone(timezone.utc).isoformat()
            db.add_change(sid, taken, trigger, baseline(snap, self.card_db) if self.scan is None
                          else {**record(self.scan, snap, self.card_db), **({"visit": visit} if visit else {})})
            self.scan_id, self.scan = sid, snap
            if db.scan_count() > len(db.changes()):  # older scans without records: make them first
                self.build_changes()
            db.prune_scans(KEEP_SCANS)
            db.prune_changes(HISTORY_MAX_BYTES)
        self._learn_cosmetics(raw, snap.taken_at)
        self.checked_at = _iso(snap.taken_at)
        db.put("checked_at", self.checked_at)
        if changed or trigger not in QUIET_TRIGGERS:
            self.scanned_at = self.checked_at
            db.put("scanned_at", self.scanned_at)
        self.errors.pop("scan", None)
        return changed

    def _learn_cosmetics(self, raw: str, taken: datetime) -> None:
        """Styles, sleeves, ... the scan found (bought in the store they are not logged): new
        ones go to History like the log's. Keys as the log's ("style:450487.FF"), so either
        source finds a cosmetic once. Not read (the output says why): nothing is learned."""
        try:
            items = json.loads(raw).get("cosmetics")
        except ValueError:
            return
        if not items:
            return
        snap = {}
        for c in items:
            info = {"kind": c["kind"], "id": str(c["id"])}
            if c.get("art_id") is not None:
                info["art_id"] = c["art_id"]
            if c.get("variant") is not None:
                info["variant"] = c["variant"]
            snap[f"{c['kind']}:{c['id']}"] = info
        db = store()
        known = db.get("cosmetics_known")
        gains = db.get("cosmetic_gains", {})
        at = taken.astimezone(timezone.utc).isoformat()
        now = cosmetics.learn(set(known) if known is not None else None, [(at, snap)], gains,
                              {k: "scan" for k in snap})
        if known is None or now != set(known):
            db.put("cosmetics_known", sorted(now))
            db.put("cosmetic_gains", gains)

    # -- views ---------------------------------------------------------------------------

    @property
    def ready(self) -> bool:
        return self.card_db is not None and self.scan is not None and bool(self.decks_by_id)

    def vault(self) -> float | None:
        """Vault progress in percent: the log's latest inventory (it follows every change in the
        running session), else the latest scan. None when neither has one. The log counts in
        tenths of a percent (355 = 35.5%, as the scan of the same moment says)."""
        inv = self.log.inventory if self.log else None
        if inv is not None and inv.seq_id >= 0:
            return round(float(inv.vault_progress) / 10, 1)
        return round(float(self.scan.vault_progress), 1) if self.scan else None

    def wc_track(self) -> dict | None:
        """The wildcard track (Boosters, Wildcards): the next reward from packs and packs to it, from
        the newer of the log's inventory (at login and after events) and the latest scan (which
        also sees packs opened since; a scan runs on leaving the pack screen)."""
        from .core import wctrack
        seen = []
        inv = self.log.inventory if self.log else None
        if inv is not None and inv.seq_id >= 0 and inv.at is not None:
            seen.append((inv.at, inv.wc_track_position))
        if self.scan is not None:  # a scan by a reader too old to read it says nothing: None
            seen.append((self.scan.taken_at, self.scan.wc_track_position))
        newest = max(seen, key=lambda x: x[0])[1] if seen else None
        # unknown when the newest source cannot say (packs may have been opened since the older one)
        return None if newest is None else wctrack.summary(newest)

    def wins(self, now: datetime | None = None) -> dict | None:
        """Daily and weekly wins (History): count, cap, next reset and the next win's reward, as the log
        last reported them. A reset that has passed since means a new period: 0 wins, the next reset."""
        p = self.log.periodic if self.log else None
        if p is None:
            return None
        now = now or datetime.now(timezone.utc)
        out = {"seen_at": _iso(p.seen_at) if p.seen_at else None}
        for kind, count, reset, rewards, period in (("daily", p.daily, p.daily_reset, p.daily_rewards, timedelta(days=1)),
                                                    ("weekly", p.weekly, p.weekly_reset, p.weekly_rewards, timedelta(days=7))):
            at = datetime.fromisoformat(reset.replace("Z", "+00:00")) if reset else None
            while at is not None and at <= now:
                count, at = 0, at + period
            cap = len(rewards) or 15
            texts = {int(n): self.labels.reward(r["key"], r["params"]) or r["key"].rsplit("/", 1)[-1].replace("_", " ")
                     for n, r in rewards.items() if str(n).isdigit()}
            out[kind] = {"wins": min(count, cap), "max": cap, "reset": at.isoformat() if at else None,
                         "next": texts.get(count + 1) if count < cap else None,
                         "remaining": _sum_rewards(t for n, t in texts.items() if n > count),
                         "upcoming": [[n, texts[n]] for n in sorted(texts) if n > count]}
        return out

    def sources(self) -> dict:
        return {
            "notes": self.notes,
            "card_db": {"file": self.card_db.path.name if self.card_db else None,
                        "folder": "Arena" if self.card_db and self.card_db.path.parent == ARENA_RAW else "samples",
                        "version": self.card_db.data_version if self.card_db else None,
                        "error": self.errors.get("card_db")},
            "log": {"file": self.log_file.name if self.log_file else None,
                    "folder": "Arena" if self.log_file and self.log_file.parent == ARENA_LOGS else "samples",
                    "started": _iso(self.log_started), "error": self.errors.get("log"),
                    "warnings": self.log.warnings if self.log else []},
            "scanned_at": self.scanned_at,
            "scan": {"id": self.scan_id,
                     "taken_at": _iso(self.scan.taken_at) if self.scan else None,
                     "printings": len(self.scan.counts) if self.scan else None,
                     "error": self.errors.get("scan")},
        }

    def build_changes(self) -> None:
        """Make the compact change records (History) for stored scans that have none yet: scans
        stored before records existed. Each record compares a scan with the one before it."""
        db = store()
        done = {sid for sid, *_ in db.changes()}
        prev = None
        for sid, taken_at, trigger, raw in db.scans():
            try:
                snap = parse_output(raw, self.card_db)
            except ReaderError:
                continue  # a stored scan the reader's checks reject: left out of History
            if sid not in done:
                db.add_change(sid, taken_at, trigger,
                              baseline(snap, self.card_db) if prev is None else record(prev, snap, self.card_db))
            prev = snap

    def backfill_track(self) -> None:
        """Once: add the wildcard track counter to change records made before records kept it,
        from the stored scans still on hand (History counts the track's wildcards from it)."""
        db = store()
        if db.get("track_backfilled"):
            return
        recs = {sid: rec for sid, _, _, rec in db.changes()}
        prev = None
        for sid, taken_at, trigger, raw in db.scans():
            try:
                snap = parse_output(raw, self.card_db)
            except ReaderError:
                continue
            rec = recs.get(sid)
            if prev is not None and rec and not rec.get("baseline") and "track" not in rec and track_of(prev, snap):
                db.add_change(sid, taken_at, trigger, {**rec, **track_of(prev, snap)})
            prev = snap
        db.put("track_backfilled", True)

    def _decks_at(self, at: datetime) -> dict:
        """The decks as they were at `at`: today's, with the log's later saves and deletions undone
        (edits from before this log are not known: those decks count as they are now)."""
        decks = dict(self.decks_by_id)
        for ts, did, old in reversed(self.log.deck_edits if self.log else []):
            if ts is None or ts <= at:
                break
            if old is None:
                decks.pop(did, None)
            else:
                decks[did] = old
        return decks

    def _mark_needed(self, entries: list[dict], formats: set[str] | None = None, precons: bool = False) -> None:
        """Mark gained cards a deck of yours was missing: it uses more copies than you owned
        before the change. Judged with the decks as they were at the scan before the change (the
        card came after it; a deck edited while crafting does not count), kept for good the first time
        (database "deck_wants_at": change id -> card name -> [[deck id, copies]]), so a card put in
        a deck later does not turn gold; which decks count follows today's deck filter."""
        db = store()
        frozen, info = db.get("deck_wants_at", {}), db.get("deck_info", {})
        changed = False
        if db.get("deck_wants_rule", 1 if db.get("deck_wants_since") else 0) < 2 and self.log_started:
            # rule 0 judged at the change's own scan, rule 1 missed decks made in between (both until
            # 2026-12-21): judged again, for the changes the logs on hand still reach (older ones keep
            # their judgement)
            reach = (self.log.deck_edits[0][0] if self.log and self.log.deck_edits else None) or self.log_started
            ids = {str(sid) for sid, at, _, _ in db.changes() if datetime.fromisoformat(at) >= reach}
            frozen = {k: v for k, v in frozen.items() if k not in ids}
            db.put("deck_wants_rule", 2)
            changed = True

        def note(d) -> None:
            nonlocal changed
            v = {"name": d.name, "description": d.description, "attributes": d.attributes}
            if info.get(d.deck_id) != v:
                info[d.deck_id], changed = v, True

        def picked(did: str) -> bool:
            v = info.get(did)
            if v is None:
                return False
            d = Deck(did, v["name"], v["description"], v["attributes"], None, 0)
            return default_deck_filter(d) if formats is None else (d.format in formats) and (precons or not d.is_precon)

        def lines(e: dict) -> list[dict]:
            out = list(e.get("cards", [])) + [c for b in e.get("opened", []) for c in b["cards"]]
            j = e.get("jump_in")
            if j:
                out += [c for p in j["packets"] for c in p["cards"]] + j["extra"] + j["prize"]
            out += [c for p in (e.get("draft") or {}).get("packs", []) for c in p["cards"]]
            return out + list((e.get("event") or {}).get("prizes", []))

        def judge(e: dict, cards: list[dict]) -> None:
            nonlocal changed
            key = str(e["id"]) if e.get("id") is not None else f"at {e['at']}"
            then = frozen.setdefault(key, {})
            missing = {c["name"] for c in cards} - then.keys()
            if missing:  # first time this card is judged: the decks of that time, kept
                decks = self._decks_at(datetime.fromisoformat(e.get("since") or e["at"]))
                made = self._decks_at(datetime.fromisoformat(e["at"]))  # decks new since then
                decks.update({k: d for k, d in made.items() if k not in decks})
                per: dict[str, list] = {n: [] for n in missing}
                for d in decks.values():
                    note(d)
                    count: Counter = Counter()
                    for zone in (d.zones or {}).values():
                        for g, n in zone.items():
                            if g in self.card_db.by_id:
                                name = self.card_db.canonical_name(g)
                                if name in per:
                                    count[name] += n
                    for name, n in count.items():
                        per[name].append([d.deck_id, n])
                then.update(per)
                changed = True
            for c in cards:
                want = max((n for did, n in then[c["name"]] if picked(did)), default=0)
                if want > c["owned"] - (c.get("delta", 0) - c.get("converted", 0)):
                    c["needed"] = True

        for e in entries:
            groups: dict[str, list] = {}  # a merged entry's cards: each with the change it came with
            for c in lines(e):
                if not c.get("cosmetic") and c.get("owned") is not None and c.get("delta", 0) - c.get("converted", 0) > 0:
                    groups.setdefault(json.dumps(c.get("src")), []).append(c)
            for src, cards in groups.items():
                judge({**e, **(json.loads(src) or {})}, cards)
        if changed:
            db.put("deck_wants_at", frozen)
            db.put("deck_info", info)

    # -- mythic rates (Wizards' drop-rate page) ---------------------------------------------

    def mythic_rates(self) -> dict[str, float]:
        """Set code -> packs per mythic, as last read from Wizards' page (sets missing: fallback)."""
        return dict((store().get("drop_rates") or {}).get("rates") or {})

    def set_names(self, codes) -> dict[str, list[str]]:
        """Each set's names in the client's text, to find it on Wizards' page."""
        return {c: [n for n in (self.labels.sets.get(c), self.labels.sets.get(c + "_Short"), self.labels.set_name(c)) if n]
                for c in codes}

    def refresh_drop_rates(self) -> dict | None:
        """Read Wizards' drop-rate page when a set on sale has no stored rate: at once when that is
        new, then daily until the page lists it. A failed read keeps what was stored and records
        the error; the sets without a rate use the fallback meanwhile."""
        if self.card_db is None:
            return None
        if self.pools is None:
            self.pools = build_pools(self.card_db)
        codes = set(self.pools)
        db = store()
        stored = db.get("drop_rates")
        if not drop_rates.due(codes, stored):
            return stored
        try:
            data = drop_rates.refresh(codes, self.set_names(codes), stored)
        except (drop_rates.DropRatePageError, OSError, ValueError) as e:
            data = {**(stored or {}), "error": str(e), "checked_for": drop_rates.missing(codes, stored),
                    "fetched_at": datetime.now(timezone.utc).isoformat()}
        db.put("drop_rates", data)
        return data

    # -- Jump In! packets ------------------------------------------------------------------

    def arena_packet_names(self) -> dict[tuple[str, str], str]:
        """(set, NAME in capitals) -> display name, for every packet the client's text names."""
        out = {}
        for key, text in self.labels.packets.items():
            m = re.fullmatch(r"(?:SJMP_PacketName_)?([A-Z0-9]+)_([\w-]+)", key)
            if m and text:
                out[(m.group(1), text.upper())] = text
        return out

    def refresh_packets(self, force: bool = False) -> dict | None:
        """Read MTGABuddy's packet lists when Arena names packets the stored lists lack or a list
        is incomplete: at once when that is new, then daily (or forced, with "Check now"). A
        failed read keeps the lists from before and records the error, shown in the tab."""
        db = store()
        stored = db.get("jumpin_packets")
        names = self.arena_packet_names()
        if not force and not jumpin_packets.due(names, stored):
            return stored
        try:
            data = jumpin_packets.refresh(names, stored)
        except (jumpin_packets.PacketPageError, OSError, ValueError) as e:
            gap = jumpin_packets.mismatch(names, stored)
            data = {**(stored or {}), "error": str(e), "checked_for": gap,
                    "fetched_at": datetime.now(timezone.utc).isoformat() if stored else None}
        db.put("jumpin_packets", data)
        return data

    def jump_in(self, one_copy: bool = False, exact: bool = False) -> dict:
        """The Jump In! tab: every packet with its cards (basic lands left out), your copies
        (capped at 4) and its progress (out of 4 per card, or out of 1 with `one_copy`). With
        `exact`, only copies of the packet's own printing count. `other` is how many copies of
        other printings you own: one copy of a printing lets you show it on every copy as a
        style, so a card you own elsewhere but not in this printing is noted."""
        stored = store().get("jumpin_packets")
        gap = jumpin_packets.mismatch(self.arena_packet_names(), stored)
        base = {"fetched_at": (stored or {}).get("fetched_at"), "error": (stored or {}).get("error"),
                "missing": gap, "source": jumpin_packets.URL, "scanned": self.scan is not None}
        if not stored:
            return {**base, "packets": []}
        counts = self.scan.counts if self.scan else {}
        owned = self.owned() if self.scan else {}
        target = 1 if one_copy else 4
        out = []
        for p in stored["packets"]:
            cards = []
            for c in p["cards"]:
                known = self.card_db.by_id.get(c["grp_id"])
                if known and int(known.rarity) == 1:  # basic lands are left out
                    continue
                name = self.card_db.canonical_name(c["grp_id"]) if known else c["name"]
                this = counts.get(c["grp_id"], 0)
                total = owned.get(name, 0)
                cards.append({**c, "name": name, "set": known.set_code if known else p["set"],
                              "owned": min(this if exact else total, 4) if self.scan else None,
                              "this": this, "other": total - this})
            slot_of = {c["grp_id"]: n for n, s in enumerate(p["slots"]) for c in s}
            for c in cards:
                c["slot"] = slot_of.get(c["grp_id"])
            have = sum(min(c["owned"] or 0, target) for c in cards)
            out.append({"key": f"{p['set']}:{p['name']}", "name": p.get("display") or p["name"].title(),
                        "set": p["set"], "set_name": self.labels.set_name(p["set"]), "colors": p["colors"],
                        "theme": p.get("theme", ""), "complete": p["complete"], "problems": p["problems"],
                        "cards": cards, "progress": have / (target * len(cards)) if cards else 0.0})
        return {**base, "packets": out}

    def packet_key(self, packet_name: str, packets: list[dict]) -> str | None:
        """The tab's key ("SET:NAME") of the packet Arena calls `packet_name`
        (SJMP_PacketName_FDN_Threshold, ECL_Giant), or None when the lists lack it."""
        m = re.fullmatch(r"(?:SJMP_PacketName_)?([A-Z0-9]+)_([\w-]+)", packet_name)
        if not m:
            return None
        flat = lambda s: re.sub(r"[^A-Z0-9]", "", s.upper())
        names = {flat(self.labels.packets.get(packet_name) or ""), flat(m.group(2))} - {""}
        for p in packets:
            if p["set"] == m.group(1) and flat(p["key"].split(":", 1)[1]) in names:
                return p["key"]
        return None

    def jump_in_offer(self, events: list[dict], one_copy: bool = False, exact: bool = False) -> dict:
        """The Jump In! packets on offer and picked (from the reader's watch), the offered ones
        ranked against the collection."""
        from .core import offer
        tab = self.jump_in(one_copy=one_copy, exact=exact)
        by_key = {p["key"]: p for p in tab["packets"]}
        out = []
        for e in events:
            def side(sels):
                rows = []
                for s in sels:
                    key = self.packet_key(s["packetName"], tab["packets"])
                    rows.append({"packet_name": s["packetName"], "key": key,
                                 "name": self.labels.packet(s["packetName"]), "colors": "".join(s.get("colors") or []),
                                 "display_grp": s.get("displayGrpId")})
                return rows
            offered, chosen = side(e.get("offered", [])), side(e.get("chosen", []))
            known = [by_key[o["key"]] for o in offered if o["key"] in by_key]
            ranking = {r["key"]: r for r in offer.rank(known, 4)} if len(known) == len(offered) else {}
            for o in offered:
                o.update({k: v for k, v in ranking.get(o["key"], {}).items() if k != "key"})
            out.append({"event": e.get("event"), "event_name": self.labels.event(e.get("event") or "Jump_In"),
                        "offered": offered, "chosen": chosen, "ranked": bool(ranking),
                        "unknown": [o["name"] for o in offered if o["key"] not in by_key]})
        return {"events": out}

    def jump_in_result(self, result: dict, one_copy: bool = False, exact: bool = False) -> dict:
        """The two packets picked, with the random-slot card each slot gave (from the finished
        deck: what the fixed cards of both packets leave over)."""
        from collections import Counter
        tab = self.jump_in(one_copy=one_copy, exact=exact)
        by_key = {p["key"]: p for p in tab["packets"]}
        picked = []
        for name in result["chosen"]:
            key = self.packet_key(name, tab["packets"])
            picked.append((name, by_key.get(key)))
        # On purpose: the counts from BEFORE the picks, so a card you had 0 of shows 0/4 next to
        # its tick, which tells at a glance that the pick gave you something new (user, 2026-12-17).
        # Once the scan after the picks is stored, its change record holds what they added.
        gained = self._picks_gain(set(result["deck"]))
        target = 1 if one_copy else 4
        for i, (name, p) in enumerate(picked):
            if p is None or not gained:
                continue
            cards = []
            for c in p["cards"]:
                d = gained.get(c["grp_id"], 0)
                if d:
                    this, total = max(0, c["this"] - d), max(0, c["this"] + c["other"] - d)
                    c = {**c, "this": this, "other": total - this, "owned": min(this if exact else total, 4)}
                cards.append(c)
            have = sum(min(c["owned"] or 0, target) for c in cards)
            picked[i] = (name, {**p, "cards": cards, "progress": have / (target * len(cards)) if cards else 0.0})
        left = Counter(result["deck"])
        for _, p in picked:
            for c in (p or {}).get("cards", []):
                if c.get("slot") is None:
                    left[c["grp_id"]] -= 1
        out = []
        for name, p in picked:
            if p is None:
                out.append({"name": self.labels.packet(name), "key": None})
                continue
            cards = [dict(c) for c in p["cards"]]
            for c in cards:
                if c.get("slot") is not None and left[c["grp_id"]] > 0:
                    left[c["grp_id"]] -= 1
                    c["got"] = True
            slots = {c["slot"] for c in cards if c.get("slot") is not None}
            found = {c["slot"] for c in cards if c.get("got")}
            out.append({**p, "cards": cards, "unmatched": len(slots - found)})
        return {"packets": out}

    def _picks_gain(self, deck: set[int]) -> dict[int, int]:
        """Copies the Jump In! picks added, by printing: the newest change record of this Arena
        session that added cards of the deck. Empty while no scan after the picks is stored."""
        if self.log_started is None:
            return {}
        for _, taken, _, record in reversed(store().changes()):
            if datetime.fromisoformat(taken) < self.log_started:
                break
            counts = {int(g): v for g, v in (record.get("counts") or {}).items()}
            gain = {g: v[1] - v[0] for g, v in counts.items() if g in deck and v[1] > v[0]}
            if gain:
                return gain
        return {}

    def bug_report(self, description: str) -> bytes:
        """What "Report a bug" saves: a zip of what can help find a bug, nothing that names the
        player. From Arena's logs (Player.log, Player-prev.log) only the part Cardwright reads
        (logparse.excerpt), cleaned of names and ids (redact.clean_log), and Cardwright's own run
        logs, cleaned too; a copy of Cardwright's database (History's records, the decks, the last
        scan and what was learned) with every UUID turned into a short stand-in (the same one each
        time, so records still match); the settings; and a note with the player's words and
        Cardwright's state. The event replies kept across Arena starts (event_messages) are in it
        too. Files every Arena install has (the card database, its texts) and the picture caches are
        left out."""
        import hashlib, io, os, sqlite3, tempfile, zipfile
        from . import __version__
        from .logparse import excerpt
        from .redact import UUID, clean_log
        winuser = (os.environ.get("USERNAME") or "",)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            lines = [
                "What happened (in the player's words):", "", description.strip() or "(nothing written)", "",
                f"Cardwright {__version__}", f"Saved {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
                f"Card database: {self.card_db.data_version if self.card_db else 'not loaded'}",
                f"Last scan: {self.scanned_at or 'none'}", f"Arena log in use: {self.log_file.name if self.log_file else 'none'}",
                "Problems Cardwright reported: " + ("; ".join(f"{k}: {v}" for k, v in self.errors.items()) or "none"),
            ]
            z.writestr("report.txt", "\n".join(lines) + "\n")
            for p in log_files() if USE_ARENA else []:
                try:
                    part = b"".join(excerpt(read_lines(p))).decode("utf-8", "replace")
                    z.writestr(f"arena/{p.name}", clean_log(part, winuser))
                except OSError as e:
                    z.writestr(f"arena/{p.name}.error.txt", str(e))
            for name in ("cardwright.log", "cardwright.prev.log"):
                p = DATA / name
                if p.is_file():
                    z.writestr(f"cardwright/{name}", clean_log(p.read_text(encoding="utf-8", errors="replace"), winuser))
            if (DATA / "settings.json").is_file():
                z.writestr("cardwright/settings.json", (DATA / "settings.json").read_text(encoding="utf-8"))
            with tempfile.TemporaryDirectory() as tmp:
                copy = Path(tmp) / "cardwright.db"
                src = sqlite3.connect(DATA / "cardwright.db")
                dst = sqlite3.connect(copy)
                with dst:
                    src.backup(dst)
                src.close()
                stand_in = lambda m: "id-" + hashlib.sha256(m.group(0).lower().encode()).hexdigest()[:12]
                dst.create_function("anon", 1, lambda v: UUID.sub(stand_in, v) if isinstance(v, str) else v)
                with dst:
                    dst.execute("DELETE FROM scans WHERE id < (SELECT max(id) FROM scans)")
                    for (table,) in dst.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                        cols = [c[1] for c in dst.execute(f'PRAGMA table_info("{table}")') if c[2].upper() in ("TEXT", "")]
                        for c in cols:
                            dst.execute(f'UPDATE "{table}" SET "{c}" = anon("{c}")')
                dst.execute("VACUUM")
                dst.close()
                z.write(copy, "cardwright/cardwright.db")
        return buf.getvalue()

    def history(self, formats: set[str] | None = None, precons: bool = False,
                offset: int = 0, limit: int | None = None) -> dict:
        """History entries from the stored change records, newest first: `limit` of them from
        `offset` (the page loads more as it scrolls), with `total`. Jump In! runs (from the
        log, kept in the database) are matched to the change that holds their cards."""
        db = store()
        if self.card_db is None:
            raise ReaderError("card_db", self.errors.get("card_db", "card database not loaded"))
        if db.scan_count() > len(db.changes()):  # scans stored before change records existed
            self.build_changes()
        self.backfill_track()
        collations = {**KNOWN_COLLATIONS, **db.get("collations", {}), **FIXED_COLLATIONS}
        learned, recs = {}, [rec for *_, rec in db.changes() if not rec.get("baseline")]
        while True:  # pack types the log never named, from their openings; one learned can
            before = len(learned)  # leave a single unknown in an earlier opening: go round again
            for rec in recs:
                learned.update(learn_collations(rec, self.card_db, {**collations, **learned}))
            if len(learned) == before:
                break
        if learned:
            collations = {**collations, **learned}
            db.put("collations", collations)
        runs, used = list(db.get("jump_in_runs", {}).values()), {}
        draft_runs, drafted = sorted(db.get("draft_runs", {}).values(), key=lambda r: r.get("completed_at") or ""), {}
        claims, placed = sorted(db.get("event_claims", {}).values(), key=lambda c: c["at"] or ""), {}
        wins_at = dailywins.wins(db.get("daily_points", {}))
        first_win = dailywins.spans(db.get("daily_points", {}))
        card_wins, gold_of = dailywins.CARD_WINS, {}
        p = self.log.periodic if self.log else None
        if p and p.daily_rewards:  # the log's own words for each win's reward
            said = {int(n): self.labels.reward(r["key"], r["params"]) or r["key"]
                    for n, r in p.daily_rewards.items() if str(n).isdigit()}
            card_wins = {n for n, t in said.items() if "card" in t.lower()}
            gold_of = {n: int(m.group(1).replace(",", "")) for n, t in said.items()
                       if n not in card_wins and (m := re.search(r"([\d,]+) Gold", t))}
        entries = []
        prev_at = None  # the scan before: what a change holds happened after it
        for sid, taken_at, trigger, rec in db.changes():
            after, prev_at = prev_at, taken_at
            if rec.get("baseline"):
                entries.append({"id": sid, "at": taken_at, "trigger": trigger, "baseline": True,
                                "title": "Initial Scan", "unique": rec["unique"], "copies": rec["copies"]})
                continue
            since = entries[-1]["at"] if entries else None
            won = dailywins.cards_won(wins_at, first_win, taken_at, since, card_wins)
            whole = {"id": sid, "at": taken_at, "since": after, "trigger": trigger, "visit": rec.get("visit"),
                     **change(rec, self.card_db, collations, won)}
            parts = split(whole)  # one entry per thing the scan holds
            dailywins.annotate_several(parts, wins_at, first_win, since, card_wins, gold_of, whole["gems"])
            for entry in parts:
                more = [jumpin.annotate(entry, runs, used, self.card_db, self.labels)]
                more.append(drafts.annotate(entry, draft_runs, drafted, placed, self.card_db, self.labels))
                more += events.annotate(entry, claims, placed, self.card_db, self.labels)
                dailywins.annotate(entry, wins_at, since, card_wins, whole["gems"])
                more.append(dailywins.annotate_gold(entry, wins_at, since, gold_of))
                entries.append(entry)
                entries.extend(m for m in more if m)
        drafts.move_fees(entries, draft_runs, drafted)
        entries = cosmetics.place(entries, list(db.get("cosmetic_gains", {}).values()), claims, placed,
                                  self.card_db, self.labels)
        entries = precon_decks.place(entries, list(db.get("precon_grants", {}).values()), self.card_db,
                                lambda g: self.labels.deck_names.get(g["loc_key"], g["loc_key"]) if g.get("loc_key") else g["name"])
        owned = self.owned() if self.scan else {}
        for e in entries:  # a style shows how many copies of its card you own
            for c in e.get("cosmetics", []) + (e.get("event") or {}).get("prizes", []):
                if c.get("cosmetic") and c.get("grp_id"):
                    c["owned"] = owned.get(c["name"], 0)
        # entries of only gold or gems (daily wins, quests): not worth a line; vault progress is always shown
        entries = [e for e in entries if not e.get("drop") and not _currency_only(e)]
        entries = dailywins.merge(_merge_packs(_merge_crafts(entries)), db.get("daily_points", {}), card_wins)[::-1]
        total = len(entries)
        entries = entries[offset:None if limit is None else offset + limit]
        self._mark_needed(entries, formats, precons)
        def sets(e: dict) -> list[str]:
            j, ev, dr = e.get("jump_in") or {}, e.get("event") or {}, e.get("draft") or {}
            cards = e.get("cards", []) + [c for p in j.get("packets", []) + dr.get("packs", []) + e.get("opened", []) for c in p["cards"]] \
                + j.get("extra", []) + j.get("lands", []) + j.get("prize", []) + ev.get("prizes", []) + e.get("cosmetics", [])
            return [c["set"] for c in cards if c.get("set")] + [p["set"] for p in e.get("packs", []) if p["set"]] \
                + [b["set"] for b in e.get("opened", []) if b["set"]] + [p["set"] for p in j.get("packets", []) + dr.get("packs", []) if p.get("set")]
        names = {c: self.labels.set_name(c) for e in entries for c in sets(e) if c}
        if GOLDEN in names:
            names[GOLDEN] = "Golden"
        return {"entries": entries, "total": total, "set_names": names, "checked_at": self.checked_at}

    def display_name(self, deck) -> str:
        key = deck.loc_key
        return self.labels.deck_names.get(key, key) if key else deck.name

    def deck_colors(self, deck) -> str:
        present = set()
        for zone in (deck.zones or {}).values():
            for g in zone:
                card = self.card_db.by_id.get(g)  # unknown ids are reported by the needs check
                if card:
                    present.update(card.color_identity)
        return "".join(c for c in "WUBRG" if c in present)

    def owned(self) -> Counter[str]:
        return owned_by_name(self.scan.counts, self.card_db)

    def banned_names(self, fmt: str, key: str = "format_bans") -> set[str]:
        """Names of the cards banned in a format (or, with key="format_commander_bans", banned as
        commander), from the ban lists Arena's log carried last."""
        titles = set(store().get(key, {}).get(fmt, []))
        return {c.name for c in self.card_db.by_id.values() if c.title_id in titles and c.name}

    def card_status(self, names: list[str]) -> dict:
        """Arena and ownership status of card names from another site (the EDHREC extension)."""
        from .core.edhrec import NameIndex
        if self._names is None or self._names[0] != self.scan_id:
            self._names = (self.scan_id, NameIndex(self.card_db, self.owned(), self.non_collectible,
                                                   self.banned_names(BAN_FORMAT),
                                                   self.banned_names(COMMANDER_BAN_FORMAT, "format_commander_bans")))
        index = self._names[1]
        return {"scanned_at": self.scanned_at, "cards": {n: index.status(n) for n in names}}

    def decks(self) -> list[dict]:
        owned = self.owned()
        out = []
        for d in sorted(self.decks_by_id.values(), key=lambda d: (d.format or "", d.is_precon, self.display_name(d).lower())):
            row = {"id": d.deck_id, "name": self.display_name(d), "format": d.format,
                   "format_label": self.labels.format(d.format), "precon": d.is_precon,
                   "colors": self.deck_colors(d), "missing_cards": None, "missing_copies": None, "missing_by_rarity": None, "missing": None,
                   "error": None, "commander": None}
            if d.zones is None:
                row["error"] = "contents unknown"
            else:
                n = deck_needs(d, owned, self.card_db)
                row["missing_cards"], row["missing_copies"] = n.missing_cards, n.missing_copies
                # rarity -> [name, copies], by name: listed when the deck's row is opened
                lists = {k: [] for k in (*RARITY_KEY.values(), "not_craftable")}
                for name, copies in n.missing.items():
                    r = craft_rarity(name, self.card_db, self.non_craftable)
                    lists[RARITY_KEY.get(r, "not_craftable")].append([name, copies])
                row["missing"] = lists
                row["missing_by_rarity"] = {k: sum(c for _, c in v) for k, v in lists.items() if v}
                commanders = sorted(d.zones.get("CommandZone") or {})
                row["commander"] = commanders[0] if commanders else None
                # hover shows the commander in the style picked for it in the deck, if any
                skin = d.skins.get(row["commander"]) if commanders else None
                styled = self.card_db.style_printing(row["commander"], skin)
                if styled in self.card_db.by_id:
                    row["commander"] = styled
                elif skin and skin.endswith("DA"):
                    row["commander_style"] = "DA"  # depth art: the closest borderless printing
            out.append(row)
        return out

    def printing(self, name: str, set_code: str | None = None) -> int | None:
        """The printing to show for a card name: of that set's packs if given, else one the user
        owns, else the newest regular printing."""
        cards = [c for c in self.card_db.by_name.get(name, []) if not c.is_token]
        if not cards:  # a canonical name of an alternate printing (e.g. Through the Omenpaths)
            if self._alt_names is None:
                self._alt_names = {}
                for g in self.card_db.alt_to_base:
                    c = self.card_db.by_id.get(g)
                    if c is not None and c.name:
                        self._alt_names.setdefault(self.card_db.canonical_name(g), []).append(c)
            cards = self._alt_names.get(name, [])
        if set_code:
            from .core.boosters import pack_set
            in_set = [c for c in cards if pack_set(c) == set_code] or [c for c in cards if c.set_code == set_code]
            cards = in_set or cards
        if not cards:
            return None
        owned = self.scan.counts if self.scan else {}
        return max(cards, key=lambda c: (owned.get(c.grp_id, 0) > 0 and not set_code, c.is_primary,
                                         not c.is_rebalanced, c.grp_id)).grp_id

    def formats(self) -> list[dict]:
        c = Counter(d.format for d in self.decks_by_id.values())
        return [{"format": f, "label": self.labels.format(f), "decks": n, "default": "Brawl" in (f or "")}
                for f, n in sorted(c.items(), key=lambda x: (-x[1], x[0] or ""))]

    def _picked(self, formats: set[str] | None, precons: bool) -> list:
        def keep(d):
            if formats is None:
                return default_deck_filter(d)
            return (d.format in formats) and (precons or not d.is_precon)
        return [d for d in self.decks_by_id.values() if keep(d)]

    def _needs(self, formats: set[str] | None, precons: bool):
        decks = self._picked(formats, precons)
        return decks, unfinished(decks, self.owned(), self.card_db)

    def boosters(self, formats: set[str] | None, precons: bool, focus: set[str] | None,
                 off: set[str] | None, weights: dict[str, float] | None, plain: bool,
                 exclusive: float | None = None, new_bonus: float | None = None,
                 odds: float | None = None, decks_bonus: float | None = None) -> dict:
        """off: sets the user left out or marked as not on sale. new_bonus, decks_bonus: in percent."""
        if self.pools is None:
            self.pools = build_pools(self.card_db)
        on = default_enabled(self.pools) - (off or set())
        _, needs = self._needs(formats, precons)
        rmap = {v: k for k, v in RARITY_KEY.items()}
        w = {rmap[k]: v for k, v in (weights or {}).items() if k in rmap} or None
        if w is not None:
            w = {**DEFAULT_WEIGHTS, **w}
        scores, unreachable = rank(self.pools, needs, self.owned(), on, focus, w, plain,
                                   DEFAULT_EXCLUSIVE if exclusive is None else exclusive,
                                   DEFAULT_NEW_BONUS if new_bonus is None else new_bonus / 100,
                                   DEFAULT_ODDS if odds is None else odds,
                                   DEFAULT_DECKS if decks_bonus is None else decks_bonus / 100,
                                   self.mythic_rates())
        # The wildcard track's share of one pack, the same for either kind of pack: a wildcard is a
        # needed card for sure, worth its rarity's weight (1 in plain count), for rarities still needed.
        ranked = [n for n in needs if focus is None or n.deck.deck_id in focus]
        need_r = {RARITY_KEY.get(craft_rarity(nm, self.card_db, self.non_craftable)) for n in ranked for nm in n.missing}
        weight = {RARITY_KEY[r]: v for r, v in (w or DEFAULT_WEIGHTS).items()}
        track = sum(per * (1.0 if plain else weight[r]) for r, per in wctrack.PER_PACK.items() if r in need_r)
        unavailable = {k: [] for k in ("common", "uncommon", "rare", "mythic", "none")}
        for name in unreachable:  # by crafting rarity: these can only be crafted
            r = craft_rarity(name, self.card_db, self.non_craftable)
            unavailable[RARITY_KEY.get(r, "none")].append(name)
        return {
            "weights": {RARITY_KEY[r]: v for r, v in DEFAULT_WEIGHTS.items()},
            "exclusive": DEFAULT_EXCLUSIVE,
            "new": round(DEFAULT_NEW_BONUS * 100),
            "odds": DEFAULT_ODDS,
            "decks": round(DEFAULT_DECKS * 100),
            "unavailable": unavailable,
            "sets": [{
                "code": s.code, "name": self.labels.set_name(s.code), "enabled": s.code in on,
                "score": round(s.score, 4), "per_pack": round(s.per_pack, 4), "new_per_pack": round(s.new_per_pack, 2), "unowned_per_pack": round(s.unowned_per_pack, 2),
                "needed": s.needed, "exclusive": s.exclusive, "others": s.others,
                "need": {RARITY_KEY[r]: names for r, names in s.need.items()},
                "pool": {RARITY_KEY[r]: n for r, n in s.pool_size.items()},
                "mythic_rate": self.mythic_rates().get(s.code), "mythic_fallback": FALLBACK_MYTHIC,
                "mythic_pack": s.code not in NO_MYTHIC_PACK,  # sold as a Mythic Booster too (the page can mark otherwise)
                "mythic_score": round(s.mythic_score, 4), "mythic_per_pack": round(s.mythic_per_pack, 4),
            } for s in scores],
            "track_value": round(track, 4),
            "pack_price": PACK_PRICE, "mythic_pack_price": MYTHIC_PACK_PRICE,
        }

    def wishlist(self, formats: set[str] | None, precons: bool, rarities: set[str] | None,
                 focus: set[str] | None, not_sold: set[str] | None = None, craft_only: bool = False) -> dict:
        decks, needs = self._needs(formats, precons)
        wc = self.scan.wildcards
        if self.pools is None:
            self.pools = build_pools(self.card_db)
        on = default_enabled(self.pools) - (not_sold or set())
        in_packs = {name for code in on for name in self.pools[code].cards}
        items = wishlist(needs, self.card_db, self.non_craftable, wc, focus, in_packs, craft_only)
        # "Needed" counts every rarity, also the ones hidden from the list.
        totals = wildcard_totals(items, wc)
        if rarities is not None:
            items = [i for i in items if RARITY_KEY.get(i.rarity) in rarities]
        names = {n.deck.deck_id: self.display_name(n.deck) for n in needs}
        return {
            "decks_considered": len(decks),
            "decks_unfinished": len(needs),
            "wildcards": totals,
            "items": [{"name": i.name,
                       "rarity": RARITY_KEY.get(i.rarity, None) if i.rarity is not None else None,
                       "copies": i.copies, "decks": [names[x] for x in i.decks],
                       "craftable_now": i.craftable_now, "craft_only": i.craft_only} for i in items],
        }
