"""Where the app lives. From source: the project folder. Packaged as
Cardwright.exe: the folder of that exe, which also holds cardwright-reader.exe, extension\\ and
the signed .xpi."""

from __future__ import annotations

import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parents[2]
DATA = APP_DIR / "data"
EXTENSION = APP_DIR / "extension"


def reader_exe() -> Path:
    """The memory reader: next to the app, else the Rust build folder (development)."""
    for p in (APP_DIR / "cardwright-reader.exe", APP_DIR / "reader" / "target" / "release" / "cardwright-reader.exe"):
        if p.is_file():
            return p
    return APP_DIR / "cardwright-reader.exe"  # the error then names where it should be


def signed_xpi() -> Path | None:
    """The newest signed EDHREC extension (made by scripts/sign_extension.py)."""
    found = [p for d in (APP_DIR, APP_DIR / "dist") for p in d.glob("cardwright-edhrec-*.xpi")]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None
