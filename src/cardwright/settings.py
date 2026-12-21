"""App settings in data/settings.json, created with defaults on first run.

    {"host": "127.0.0.1", "port": 27315}

The host must be a loopback address (ground rule 3: the app is reachable from this computer
only). The port default avoids 8765, which AnkiConnect (an Anki add-on) also uses.
"""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path

DEFAULTS = {"host": "127.0.0.1", "port": 27315,
            "arena_folder": None,  # MTG Arena's install folder, found at start or chosen on the Setup tab
            "arena_source": None,  # how it was found: Steam, Epic, standalone installer, chosen
            "setup_done": False,  # the Setup tab opens by itself until its Done button is pressed
            "image_cache_limit": True,  # keep the card image cache under image_cache_gb
            "image_cache_gb": 5,
            "check_updates": True,  # ask GitHub at launch whether a newer Cardwright is out
            "update_dismissed": None}  # the version whose pop-up got "Not now": not offered by pop-up again


class SettingsError(Exception):
    pass


def check_address(host: str, port) -> tuple[str, int]:
    try:
        if not ipaddress.ip_address(host).is_loopback:
            raise ValueError
    except ValueError:
        raise SettingsError(f"host {host!r} is not a loopback address such as 127.0.0.1: "
                            "Cardwright only listens on this computer") from None
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        raise SettingsError(f"port {port!r} must be a number from 1024 to 65535")
    return host, port


def save(folder: Path, **changes) -> dict:
    """Change some settings, keeping the rest of the file as it is."""
    data = load(folder)
    data.update(changes)
    (folder / "settings.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def load(folder: Path) -> dict:
    path = folder / "settings.json"
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(DEFAULTS, indent=2) + "\n", encoding="utf-8")
        return dict(DEFAULTS)
    try:
        data = {**DEFAULTS, **json.loads(path.read_text(encoding="utf-8"))}
    except ValueError as e:
        raise SettingsError(f"{path} is not valid JSON: {e}") from None
    check_address(data["host"], data["port"])
    return data
