"""Finding MTG Arena's folder (arena.py), with made-up Steam, Epic and standalone folders.
Nothing outside the test's temporary folder is read."""

import json

from cardwright import arena


def make_install(folder):
    raw = folder / "MTGA_Data" / "Downloads" / "Raw"
    raw.mkdir(parents=True)
    (raw / "Raw_CardDatabase_abc123.mtga").write_bytes(b"")
    return folder


def no_system(monkeypatch, tmp_path, steam=None, epic=None, program_files=()):
    monkeypatch.setattr(arena, "steam_root", lambda: steam)
    monkeypatch.setattr(arena, "epic_manifests", lambda: epic or tmp_path / "no-epic")
    monkeypatch.setattr(arena, "_program_files", lambda: list(program_files))


def test_install_folder_from_any_level(tmp_path):
    root = make_install(tmp_path / "MTGA")
    for given in (root, root / "MTGA_Data", root / "MTGA_Data" / "Downloads", root / "MTGA_Data" / "Downloads" / "Raw"):
        assert arena.install_folder(given) == root
    assert arena.install_folder(tmp_path) is None
    assert arena.install_folder(tmp_path / "nowhere") is None


def test_steam_second_library(tmp_path, monkeypatch):
    steam = tmp_path / "Steam"
    (steam / "steamapps").mkdir(parents=True)
    lib = tmp_path / "SteamLibrary"
    (steam / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n\t"1"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n'
        % (str(steam).replace("\\", "\\\\"), str(lib).replace("\\", "\\\\")), encoding="utf-8")
    game = make_install(lib / "steamapps" / "common" / "MTGA")
    no_system(monkeypatch, tmp_path, steam=steam)
    found = arena.detect()
    assert found.folder == game and found.source == "Steam"


def test_epic(tmp_path, monkeypatch):
    manifests = tmp_path / "Manifests"
    manifests.mkdir()
    game = make_install(tmp_path / "Epic Games" / "MagicTheGathering")
    (manifests / "x.item").write_text(json.dumps({"DisplayName": "Magic: The Gathering Arena", "InstallLocation": str(game)}))
    (manifests / "y.item").write_text(json.dumps({"DisplayName": "Other Game", "InstallLocation": str(tmp_path)}))
    (manifests / "broken.item").write_text("{not json")
    no_system(monkeypatch, tmp_path, epic=manifests)
    assert arena.detect() == arena.Found(game, "Epic")


def test_standalone(tmp_path, monkeypatch):
    pf = tmp_path / "Program Files"
    game = make_install(pf / "Wizards of the Coast" / "MTGA")
    no_system(monkeypatch, tmp_path, program_files=[pf])
    assert arena.detect() == arena.Found(game, "standalone installer")


def test_saved_folder_first_then_search(tmp_path, monkeypatch):
    saved = make_install(tmp_path / "Games" / "MTGA")
    no_system(monkeypatch, tmp_path)
    assert arena.locate(str(saved)) == arena.Found(saved, "settings")
    assert arena.locate(str(tmp_path / "moved-away")) is None  # saved folder gone, nothing found
    assert arena.locate(None) is None
