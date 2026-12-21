"""Collection source: the read-only memory reader (``reader/``, a Rust program).

Runs ``cardwright-reader.exe``, parses its JSON, and adds checks the reader cannot do alone:

- every owned ``GrpId`` must exist in the card database;
- calibration: right after the client's startup message, before any unlogged action, the
  wildcards, gold and gems in memory must equal the log's. Crafting and opening packs are not
  logged, so the comparison is only meaningful at that moment; ``calibrate`` is a separate call.

Any failed check raises ``ReaderError``: no numbers are returned that the checks did not prove.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..carddb import CardDB
from ..logparse import Inventory

from ..paths import reader_exe

DEFAULT_EXE = reader_exe()


class ReaderError(Exception):
    def __init__(self, check: str, message: str, checks: list | None = None):
        super().__init__(f"{check}: {message}")
        self.check = check
        self.checks = checks or []


@dataclass(frozen=True, slots=True)
class MemorySnapshot:
    taken_at: datetime
    arena_build: str | None  # card database data version at scan time
    counts: dict[int, int]  # GrpId -> copies owned
    wildcards: dict[str, int]
    gold: int
    gems: int
    vault_progress: float
    boosters: list[dict]
    elapsed_ms: int
    reads: int
    checks: list[dict]
    source: str = "memory"
    wc_track_position: int | None = None  # packs on the wildcard track, 0-29 (readers from 2026-12-18 on)


def parse_output(raw: str, card_db: CardDB) -> MemorySnapshot:
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise ReaderError("output", f"reader printed invalid JSON ({e})") from None
    if not data.get("ok"):
        raise ReaderError(data.get("failed_check", "unknown"), data.get("error", "no error text"), data.get("checks"))
    counts = {int(k): int(v) for k, v in data["counts"].items()}
    unknown = [g for g in counts if g not in card_db.by_id]
    if unknown:
        raise ReaderError("known_cards", f"{len(unknown)} owned ids not in card database "
                                         f"{card_db.data_version}, e.g. {unknown[:5]}", data.get("checks"))
    inv = data["inventory"]
    return MemorySnapshot(
        taken_at=datetime.fromtimestamp(data["taken_at"], tz=timezone.utc),
        arena_build=card_db.data_version,
        counts=counts,
        wildcards=dict(inv["wildcards"]),
        gold=inv["gold"],
        gems=inv["gems"],
        vault_progress=inv["vault_progress"],
        boosters=list(data.get("boosters") or []),
        elapsed_ms=data.get("elapsed_ms", 0),
        reads=data.get("reads", 0),
        wc_track_position=inv.get("wc_track_position"),
        checks=list(data.get("checks") or []) + [{"name": "known_cards", "ok": True, "detail": f"{len(counts)} ids"}],
    )


def scan(card_db: CardDB, exe: Path = DEFAULT_EXE, process: str = "MTGA.exe", timeout_s: float = 30) -> MemorySnapshot:
    """Run one read-only scan of the running client."""
    return parse_output(run_reader(exe, process, timeout_s), card_db)


def run_reader(exe: Path = DEFAULT_EXE, process: str = "MTGA.exe", timeout_s: float = 30, extra: tuple[str, ...] = ()) -> str:
    """Run the reader once and return its raw JSON line (not yet checked)."""
    if not exe.is_file():
        raise ReaderError("reader_missing", f"{exe} not built (cargo build --release in reader/)")
    try:
        # no console window: the packaged app has none, so Windows would open one for the reader
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run([str(exe), "--process", process, *extra], capture_output=True, text=True, timeout=timeout_s,
                              creationflags=flags)
    except subprocess.TimeoutExpired:
        raise ReaderError("timeout", f"reader took longer than {timeout_s}s") from None
    return proc.stdout.strip()


def read_jump_in(exe: Path = DEFAULT_EXE, process: str = "MTGA.exe") -> list[dict]:
    """The Jump In! packets on offer and picked, per joined event with Jump In! data:
    [{"event": "Jump_In", "offered": [{"packetName": ..., "colors": [...], ...}], "chosen": [...]}].
    Raises ReaderError when the read cannot be trusted."""
    raw = run_reader(exe, process, timeout_s=15, extra=("--jump-in",))
    try:
        data = json.loads(raw)
    except ValueError:
        raise ReaderError("output", "the reader printed no JSON") from None
    if not data.get("ok"):
        raise ReaderError(data.get("failed_check") or "unknown", data.get("error") or "the reader failed")
    events = data.get("events")
    if not isinstance(events, list) or any(not isinstance(p.get("packetName"), str)
                                            for e in events for p in e.get("offered", []) + e.get("chosen", [])):
        raise ReaderError("plausible", "Jump In! data without packet names")
    return events


def calibrate(snapshot: MemorySnapshot, log_inventory: Inventory) -> list[str]:
    """Differences between memory and the log's latest inventory; empty means they agree.

    Only meaningful when no booster was opened and nothing crafted since the log's inventory.
    """
    diffs = []
    for k, v in log_inventory.wildcards.items():
        if snapshot.wildcards.get(k) != v:
            diffs.append(f"{k} wildcards: memory {snapshot.wildcards.get(k)}, log {v}")
    if snapshot.gold != log_inventory.gold:
        diffs.append(f"gold: memory {snapshot.gold}, log {log_inventory.gold}")
    if snapshot.gems != log_inventory.gems:
        diffs.append(f"gems: memory {snapshot.gems}, log {log_inventory.gems}")
    return diffs
