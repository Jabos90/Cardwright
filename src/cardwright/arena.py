"""Find MTG Arena's install folder: Steam, Epic, the standalone installer, or a folder the user
picked. Read-only: looks at folders, Steam's library list and Epic's install manifests.

An install folder is valid if it holds MTGA_Data\\Downloads\\Raw\\Raw_CardDatabase_*.mtga.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from .carddb import DB_GLOB

RAW = Path("MTGA_Data") / "Downloads" / "Raw"


@dataclass
class Found:
    folder: Path  # the install folder (the one with MTGA.exe and MTGA_Data)
    source: str  # "Steam", "Epic", "standalone installer", "settings", "chosen"

    @property
    def raw(self) -> Path:
        return self.folder / RAW


def install_folder(path: str | Path) -> Path | None:
    """The install folder for a path the user gave: the MTGA folder, MTGA_Data, Downloads or Raw."""
    p = Path(path).expanduser()
    for candidate in (p, *p.parents[:3]):
        if any((candidate / RAW).glob(DB_GLOB)):
            return candidate
    return None


# ---------- where to look ----------

def _program_files() -> list[Path]:
    return [Path(os.environ.get(v)) for v in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432") if os.environ.get(v)]


def steam_root() -> Path | None:
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                return Path(winreg.QueryValueEx(k, "SteamPath")[0])
        except OSError:
            pass
    for pf in _program_files():
        if (pf / "Steam").is_dir():
            return pf / "Steam"
    return None


def steam_libraries(root: Path) -> list[Path]:
    libs = [root]
    vdf = root / "steamapps" / "libraryfolders.vdf"
    if vdf.is_file():
        text = vdf.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r'"path"\s+"((?:[^"\\]|\\.)*)"', text):
            p = Path(m.group(1).replace("\\\\", "\\"))
            if p not in libs:
                libs.append(p)
    return libs


def epic_manifests() -> Path:
    return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"


def epic_folders(manifests: Path) -> list[Path]:
    out = []
    if manifests.is_dir():
        for item in manifests.glob("*.item"):
            try:
                data = json.loads(item.read_text(encoding="utf-8", errors="replace"))
            except ValueError:
                continue
            if "magic" in str(data.get("DisplayName", "")).lower() and data.get("InstallLocation"):
                out.append(Path(data["InstallLocation"]))
    return out


def candidates() -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    root = steam_root()
    if root:
        out += [(lib / "steamapps" / "common" / "MTGA", "Steam") for lib in steam_libraries(root)]
    out += [(p, "Epic") for p in epic_folders(epic_manifests())]
    out += [(pf / "Wizards of the Coast" / "MTGA", "standalone installer") for pf in _program_files()]
    return out


def detect() -> Found | None:
    for folder, source in candidates():
        if install_folder(folder) == folder:
            return Found(folder, source)
    return None


def locate(saved: str | None) -> Found | None:
    """The folder from settings if it is still valid, else the first one found."""
    if saved:
        folder = install_folder(saved)
        if folder:
            return Found(folder, "settings")
    return detect()
