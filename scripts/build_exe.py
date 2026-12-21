"""Build the app for sharing: release/Cardwright/ with everything a friend needs.

    uv run python scripts/build_exe.py

    release/Cardwright/
        Cardwright.exe          the app, Python included (PyInstaller, one file)
        cardwright-reader.exe   the memory reader (built with `cargo build --release` in reader/)
        extension/              the EDHREC extension, for Chrome and Edge (Load unpacked)
        cardwright-edhrec-*.xpi the signed Firefox extension, if scripts/sign_extension.py made one
        README.txt              how to start it
        licenses/               Cardwright's licence and the reader's (scry-2), both MIT
    release/Cardwright-<version>.zip   the same files in a Cardwright folder, to share or publish

Running Cardwright.exe from release/Cardwright makes its data/ folder there (your settings, scans
and database); a rebuild keeps it. The zip holds only the files listed above, never data/.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
OUT = ROOT / "release" / "Cardwright"
READER = ROOT / "reader" / "target" / "release" / "cardwright-reader.exe"
EXT_FILES = ["manifest.json", "background.js", "content.js", "content.css", "app.js", "options.html", "options.js", "icon.svg"]

README = """Cardwright
==========

Start Cardwright.exe. The app opens in your browser, and Cardwright's icon (a green card)
appears in the notification area at the bottom right of the taskbar (it may be under the ^
arrow). Click it to open the app again; right-click it for Show log and Quit Cardwright.
Starting Cardwright.exe again just opens the one that already runs.

On first start Cardwright looks for MTG Arena itself (Steam, Epic, or the standard install
folder). If it cannot find it, it asks for the path to MTGA.exe.

Your collection is read from MTG Arena while it runs, read-only, and never leaves this computer.
Windows may ask to allow Cardwright.exe the first time, because it is not from a known publisher.

EDHREC extension (optional): see Options (the gear at the top right) in the app.
"""


def run(cmd: list[str]) -> None:
    print(">", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT)


def version() -> str:
    text = (ROOT / "src" / "cardwright" / "__init__.py").read_text(encoding="utf-8")
    return text.split('__version__ = "', 1)[1].split('"', 1)[0]


def make_zip() -> Path:
    """The release to share: the files the build put in OUT, by name, so the user's data/ folder
    (and anything else the running app wrote there) never goes in."""
    names = ["Cardwright.exe", "cardwright-reader.exe", "README.txt", "licenses/LICENSE.txt", "licenses/LICENSE-scry2.txt"]
    names += [f"extension/{f}" for f in EXT_FILES] + [p.name for p in OUT.glob("cardwright-edhrec-*.xpi")]
    out = OUT.with_name(f"Cardwright-{version()}.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in names:
            z.write(OUT / name, f"Cardwright/{name}")
    return out


def main() -> int:
    if not READER.is_file():
        print(f"missing {READER}: build it with `cargo build --release` in reader/", file=sys.stderr)
        return 1
    icon = ROOT / "packaging" / "cardwright.ico"
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
         "--name", "Cardwright", "--icon", str(icon), "--paths", str(ROOT / "src"),
         "--add-data", f"{ROOT / 'src' / 'cardwright' / 'web'};cardwright/web",
         "--add-data", f"{icon};.",
         "--distpath", str(BUILD / "dist"), "--workpath", str(BUILD / "work"), "--specpath", str(BUILD),
         str(ROOT / "packaging" / "launch.py")])
    if OUT.exists():
        try:  # renaming fails as a whole while Cardwright.exe runs from it, so nothing is half deleted
            old = OUT.with_name("Cardwright.old")
            if old.exists():
                shutil.rmtree(old)
            OUT.rename(old)
        except PermissionError:
            print(f"cannot replace {OUT}: Cardwright.exe from it is running. Quit it in the tray icon's menu first.",
                  file=sys.stderr)
            return 1
    (OUT / "extension").mkdir(parents=True)
    old = OUT.with_name("Cardwright.old")
    if (old / "data").exists():  # the user's own data (scans, History, settings) stays
        shutil.move(str(old / "data"), str(OUT / "data"))
    if old.exists():
        shutil.rmtree(old)
    (OUT / "licenses").mkdir()
    shutil.copy2(BUILD / "dist" / "Cardwright.exe", OUT / "Cardwright.exe")
    shutil.copy2(READER, OUT / "cardwright-reader.exe")
    for f in EXT_FILES:
        shutil.copy2(ROOT / "extension" / f, OUT / "extension" / f)
    xpis = sorted((ROOT / "dist").glob("cardwright-edhrec-*.xpi"), key=lambda p: p.stat().st_mtime)
    if xpis:
        shutil.copy2(xpis[-1], OUT / xpis[-1].name)
    shutil.copy2(ROOT / "LICENSE", OUT / "licenses" / "LICENSE.txt")
    shutil.copy2(ROOT / "reader" / "LICENSE-scry2", OUT / "licenses" / "LICENSE-scry2.txt")
    (OUT / "README.txt").write_text(README, encoding="utf-8")
    size = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    print(f"built {OUT} ({size / 1e6:.1f} MB){'' if xpis else '; no signed Firefox extension yet'}")
    zipped = make_zip()
    print(f"zipped {zipped} ({zipped.stat().st_size / 1e6:.1f} MB, without data/)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
