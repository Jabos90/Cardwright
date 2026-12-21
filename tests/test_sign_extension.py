"""The signing script's offline parts: the package and the token. Nothing is sent."""

import base64
import hashlib
import hmac
import io
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import sign_extension as se  # noqa: E402


def test_package_has_the_addon_at_its_root():
    z = zipfile.ZipFile(io.BytesIO(se.package()))
    assert sorted(z.namelist()) == sorted(se.FILES)
    m = json.loads(z.read("manifest.json"))
    gecko = m["browser_specific_settings"]["gecko"]
    assert gecko["id"] and gecko["data_collection_permissions"] == {"required": ["none"]}
    assert "service_worker" not in m["background"] and m["background"]["scripts"]  # Firefox's package only
    assert "service_worker" in json.loads((se.EXT / "manifest.json").read_text())["background"]  # Chrome keeps it
    assert se.package() == se.package()  # same files, same bytes


def test_token_is_a_valid_hs256_jwt():
    t = se.token("user:1:2", "not-a-real-secret")
    head, body, sig = t.split(".")
    pad = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
    assert json.loads(base64.urlsafe_b64decode(pad(head))) == {"alg": "HS256", "typ": "JWT"}
    claims = json.loads(base64.urlsafe_b64decode(pad(body)))
    assert claims["iss"] == "user:1:2" and claims["exp"] - claims["iat"] == 60 and claims["jti"]
    want = hmac.new(b"not-a-real-secret", f"{head}.{body}".encode(), hashlib.sha256).digest()
    assert base64.urlsafe_b64decode(pad(sig)) == want


def test_missing_keys_explain_where_to_put_them(monkeypatch, tmp_path):
    monkeypatch.delenv("AMO_JWT_ISSUER", raising=False)
    monkeypatch.delenv("AMO_JWT_SECRET", raising=False)
    monkeypatch.setattr(se, "KEYS", tmp_path / "amo-keys.json")
    try:
        se.keys()
        raise AssertionError("expected SignError")
    except se.SignError as e:
        assert "AMO_JWT_ISSUER" in str(e) and "amo-keys.json" in str(e)
