"""Sign the EDHREC extension with Mozilla, as an unlisted (private) add-on, so Firefox keeps it
installed across restarts.

    uv run python scripts/sign_extension.py            # sign the version in manifest.json
    uv run python scripts/sign_extension.py --bump     # first raise the last version number
    uv run python scripts/sign_extension.py --dry-run  # only build and check the package

What it sends: the files of `extension/` (the add-on's own code, nothing from your collection,
decks or logs) to addons.mozilla.org. Unlisted means it is never shown on the site; Mozilla
signs it and the signed .xpi is saved in `Cardwright/dist/`.

Your API keys (addons.mozilla.org > Tools > Manage API Keys) are read from the environment
variables AMO_JWT_ISSUER and AMO_JWT_SECRET, or from `Cardwright/data/amo-keys.json`:

    {"issuer": "user:12345:67", "secret": "..."}

`data/` is never committed. The script never prints the keys.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import io
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT = ROOT / "extension"
DIST = ROOT / "dist"
KEYS = ROOT / "data" / "amo-keys.json"
API = "https://addons.mozilla.org/api/v5"
# the add-on itself; README.md is for people, not Firefox
FILES = ["manifest.json", "background.js", "content.js", "content.css", "app.js", "options.html", "options.js", "icon.svg"]
WAIT = 15 * 60  # seconds to wait for validation and signing


class SignError(Exception):
    pass


# ---------- package ----------

def manifest() -> dict:
    return json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))


def bump() -> str:
    m = manifest()
    parts = m["version"].split(".")
    parts[-1] = str(int(parts[-1]) + 1)
    m["version"] = ".".join(parts)
    (EXT / "manifest.json").write_text(json.dumps(m, indent=2) + "\n", encoding="utf-8", newline="\n")
    return m["version"]


def package() -> bytes:
    """The extension as a zip with manifest.json at its root."""
    missing = [f for f in FILES if not (EXT / f).is_file()]
    if missing:
        raise SignError(f"missing in extension/: {', '.join(missing)}")
    m = manifest()
    gecko = m.get("browser_specific_settings", {}).get("gecko", {})
    if not gecko.get("id"):
        raise SignError("manifest.json has no browser_specific_settings.gecko.id")
    if "data_collection_permissions" not in gecko:
        raise SignError("manifest.json has no gecko.data_collection_permissions (Mozilla requires it)")
    # Firefox runs background.scripts; service_worker is there for Chrome and Edge only
    m.get("background", {}).pop("service_worker", None)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in FILES:
            info = zipfile.ZipInfo(f, date_time=(2026, 1, 1, 0, 0, 0))  # same bytes for the same files
            info.compress_type = zipfile.ZIP_DEFLATED
            data = json.dumps(m, indent=2).encode() + b"\n" if f == "manifest.json" else (EXT / f).read_bytes()
            z.writestr(info, data)
    return buf.getvalue()


# ---------- authentication ----------

def keys() -> tuple[str, str]:
    issuer, secret = os.environ.get("AMO_JWT_ISSUER"), os.environ.get("AMO_JWT_SECRET")
    if not (issuer and secret) and KEYS.is_file():
        try:
            data = json.loads(KEYS.read_text(encoding="utf-8"))
            issuer, secret = data.get("issuer"), data.get("secret")
        except ValueError:
            raise SignError(f"{KEYS} is not valid JSON") from None
    if not (issuer and secret):
        raise SignError("no API keys: set AMO_JWT_ISSUER and AMO_JWT_SECRET, or create "
                        f"{KEYS} with \"issuer\" and \"secret\" (see the top of this script)")
    return issuer, secret


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def token(issuer: str, secret: str) -> str:
    """A JSON Web Token (HS256) as addons.mozilla.org expects; valid for one minute."""
    now = int(time.time())
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = _b64(json.dumps({"iss": issuer, "jti": secrets.token_hex(16), "iat": now, "exp": now + 60}).encode())
    sig = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(sig)}"


# ---------- API ----------

class Amo:
    def __init__(self, issuer: str, secret: str):
        self.issuer, self.secret = issuer, secret

    def call(self, method: str, url: str, body: bytes | None = None, ctype: str | None = None, raw: bool = False):
        if not url.startswith("https://addons.mozilla.org/"):
            url = API + url
        headers = {"Authorization": f"JWT {token(self.issuer, self.secret)}", "User-Agent": "cardwright-sign/1"}
        if ctype:
            headers["Content-Type"] = ctype
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
                return data if raw else json.loads(data or b"{}")
        except urllib.error.HTTPError as e:
            if e.code == 404 and method == "GET" and not raw:
                return None
            detail = e.read().decode("utf-8", "replace")[:2000]
            if e.code in (401, 403):
                hint = ""
                if "decoding signature" in detail:
                    hint = ("\nThe secret does not match the issuer Mozilla has on file. Generate new credentials at "
                            "https://addons.mozilla.org/developers/addon/api/key/ and save both new values "
                            "(generating again makes the old secret invalid).")
                raise SignError(f"addons.mozilla.org refused the keys ({e.code}): {detail}{hint}") from None
            raise SignError(f"{method} {url} failed ({e.code}): {detail}") from None

    def upload(self, xpi: bytes, name: str) -> str:
        boundary = uuid.uuid4().hex
        parts = [
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"channel\"\r\n\r\nunlisted\r\n".encode(),
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"upload\"; filename=\"{name}\"\r\n"
            "Content-Type: application/zip\r\n\r\n".encode() + xpi + b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ]
        r = self.call("POST", "/addons/upload/", b"".join(parts), f"multipart/form-data; boundary={boundary}")
        return r["uuid"]

    def wait_validated(self, upload: str) -> None:
        end = time.time() + WAIT
        while time.time() < end:
            r = self.call("GET", f"/addons/upload/{upload}/")
            if r and r.get("processed"):
                v = r.get("validation") or {}
                for m in v.get("messages", []):
                    if m.get("type") in ("error", "warning"):
                        print(f"  {m['type']}: {m.get('message', '')}".rstrip(), flush=True)
                if not r.get("valid"):
                    raise SignError("Mozilla's validator rejected the package: " +
                                    "; ".join(m.get("message", "") for m in v.get("messages", []) if m.get("type") == "error"))
                return
            time.sleep(5)
        raise SignError("validation took too long; run the script again later")

    def submit(self, guid: str, upload: str) -> int:
        if self.call("GET", f"/addons/addon/{guid}/") is None:  # first signing: create the add-on
            r = self.call("POST", "/addons/addon/", json.dumps({"version": {"upload": upload}}).encode(), "application/json")
            return r["latest_unlisted_version"]["id"]
        r = self.call("POST", f"/addons/addon/{guid}/versions/", json.dumps({"upload": upload}).encode(), "application/json")
        return r["id"]

    def wait_signed(self, guid: str, version_id: int) -> str:
        end = time.time() + WAIT
        while time.time() < end:
            v = self.call("GET", f"/addons/addon/{guid}/versions/{version_id}/")
            f = (v or {}).get("file") or {}
            if f.get("status") == "public" and f.get("url"):
                return f["url"]
            if f.get("status") == "disabled":
                raise SignError("Mozilla did not sign this version (status: disabled); see your add-on's page on addons.mozilla.org")
            time.sleep(10)
        raise SignError("signing took too long; the signed file will appear on your add-on's page on addons.mozilla.org")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bump", action="store_true", help="raise the last part of the version first")
    ap.add_argument("--dry-run", action="store_true", help="only build and check the package; send nothing")
    a = ap.parse_args(argv)
    try:
        if a.bump:
            print(f"version raised to {bump()}")
        m = manifest()
        guid, version = m["browser_specific_settings"]["gecko"]["id"], m["version"]
        xpi = package()
        name = f"cardwright-edhrec-{version}.xpi"
        print(f"package {name}: {len(FILES)} files, {len(xpi):,} bytes")
        if a.dry_run:
            DIST.mkdir(exist_ok=True)
            (DIST / f"unsigned-{name}").write_bytes(xpi)
            print(f"dry run: wrote {DIST / f'unsigned-{name}'}; nothing was sent")
            return 0
        amo = Amo(*keys())
        print("uploading to addons.mozilla.org (unlisted)…", flush=True)
        upload = amo.upload(xpi, name)
        print("validating…", flush=True)
        amo.wait_validated(upload)
        print("submitting for signing…", flush=True)
        version_id = amo.submit(guid, upload)
        print("waiting for the signature (usually a minute or two)…", flush=True)
        url = amo.wait_signed(guid, version_id)
        DIST.mkdir(exist_ok=True)
        out = DIST / name
        out.write_bytes(amo.call("GET", url, raw=True))
        print(f"signed: {out}")
        print("Install it in Firefox: about:addons > gear menu > Install Add-on From File…")
        return 0
    except SignError as e:
        hint = "\nThis version number was used before: run again with --bump." if "already exists" in str(e) else ""
        print(f"sign_extension: {e}{hint}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
