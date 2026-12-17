import os
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

os.environ["ICHOS_AUTH_DIR"] = tempfile.mkdtemp(prefix="ichos-test-")
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

import auth
import google_auth as google

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def web(monkeypatch):
    for k, v in {"ICHOS_GOOGLE_CLIENT_ID": "cid", "ICHOS_GOOGLE_CLIENT_SECRET": "s",
                 "ICHOS_ALLOWED_EMAILS": "Me@Example.com", "ICHOS_PUBLIC_URL": "https://ichos.test"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(google, "_jwks", {"keys": {"k": KEY.public_key()}, "fetched_at": time.monotonic()})
    return TestClient(auth.app, base_url="https://ichos.test", follow_redirects=False)


def sign_in(web, monkeypatch, key=KEY, next="/", state=None, **claims):
    r = web.get("/auth/google", params={"next": next})
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    assert q["redirect_uri"] == "https://ichos.test/auth/google/callback" and q["code_challenge_method"] == "S256"
    now = int(time.time())
    token = jwt.encode({"iss": "https://accounts.google.com", "aud": "cid", "sub": "1", "iat": now, "exp": now + 60,
                        "nonce": q["nonce"], "email": "me@example.com", "email_verified": True, **claims},
                       key, "RS256", headers={"kid": "k"})
    monkeypatch.setattr(google, "_http_json", lambda url, form=None: (200, {"id_token": token}))
    return web.get("/auth/google/callback", params={"code": "c", "state": state or q["state"]})


def test_allowed_then_logout(web, monkeypatch):
    assert web.get("/auth/check").status_code == 401
    r = sign_in(web, monkeypatch)
    assert r.headers["location"] == "/"
    cookie = next(c for c in r.headers.get_list("set-cookie") if c.startswith("__Host-ichos="))
    assert all(x in cookie for x in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"))
    assert web.get("/auth/check").status_code == 204
    assert web.get("/auth/me").json() == {"email": "me@example.com"}
    monkeypatch.setenv("ICHOS_ALLOWED_EMAILS", "someone@else.com")  # removed from the list
    assert web.get("/auth/check").status_code == 401
    monkeypatch.setenv("ICHOS_ALLOWED_EMAILS", "me@example.com")
    web.post("/auth/logout")
    assert web.get("/auth/check").status_code == 401


@pytest.mark.parametrize("bad,error", [
    ({"email": "stranger@gmail.com"}, "not_allowed"), ({"email_verified": False}, "unverified"),
    ({"aud": "other"}, "failed"), ({"iss": "https://evil"}, "failed"), ({"nonce": "x"}, "failed"),
    ({"exp": 1}, "failed"), ({"key": OTHER}, "failed"), ({"state": "wrong"}, "expired")])
def test_refused(web, monkeypatch, bad, error):
    assert sign_in(web, monkeypatch, **bad).headers["location"] == f"/auth/login?error={error}"
    assert web.get("/auth/check").status_code == 401


def test_forged_and_expired_sessions(web, monkeypatch):
    for value in ("", "x", auth.flows.dumps("me@example.com")):  # last: right key, wrong purpose
        assert web.get("/auth/check", headers={"Cookie": f"__Host-ichos={value}"}).status_code == 401
    good = {"Cookie": "__Host-ichos=" + auth.sessions.dumps("me@example.com")}
    assert web.get("/auth/check", headers=good).status_code == 204
    monkeypatch.setattr(auth, "SESSION_DAYS", -1)
    assert web.get("/auth/check", headers=good).status_code == 401


def test_callback_without_flow_and_cancel(web):
    assert "expired" in web.get("/auth/google/callback?code=c&state=s").headers["location"]
    q = parse_qs(urlsplit(web.get("/auth/google").headers["location"]).query)
    r = web.get("/auth/google/callback", params={"error": "access_denied", "state": q["state"][0]})
    assert "denied" in r.headers["location"]


@pytest.mark.parametrize("target", ["//evil.com", "https://evil.com", "/\\evil.com", "/auth/google", "x"])
def test_no_open_redirect(web, monkeypatch, target):
    assert sign_in(web, monkeypatch, next=target).headers["location"] == "/"


def test_unconfigured_is_closed(web, monkeypatch):
    monkeypatch.setenv("ICHOS_ALLOWED_EMAILS", "")
    assert "set up" in web.get("/auth/login").text
    assert "not_configured" in web.get("/auth/google").headers["location"]
    assert web.get("/auth/check").status_code == 401
