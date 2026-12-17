"""Ichos sign-in service. nginx asks /auth/check before every request to the converter.

Separate from app.py on purpose: the converter handles untrusted files, so it gets neither
the Google secret nor internet access.
"""
import html
import logging
import os
import secrets
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer

import google_auth as google

log = logging.getLogger("uvicorn.error")
SESSION_DAYS = 7
SESSION, FLOW = "__Host-ichos", "__Secure-ichos-flow"
FLOW_PATH = "/auth/google"
ERRORS = {
    "not_configured": "Google sign-in isn't set up on this server yet.",
    "denied": "Sign-in was cancelled.",
    "expired": "That sign-in attempt expired. Please try again.",
    "unverified": "That Google account's email address isn't verified.",
    "not_allowed": "That Google account isn't allowed to use Ichos.",
    "failed": "Sign-in failed. Please try again.",
}


def load_key():
    """Signing key, made on first start. Delete the file and restart to sign everyone out."""
    path = Path(os.environ.get("ICHOS_AUTH_DIR", "/var/lib/ichos-auth")) / "session.key"
    if not path.exists():
        path.touch(0o600)
        path.write_text(secrets.token_urlsafe(48))
    key = path.read_text().strip()
    if len(key) < 32:
        raise RuntimeError(f"{path} is damaged; delete it and restart")
    return key


KEY = load_key()
sessions = URLSafeTimedSerializer(KEY, salt="ichos.session")
flows = URLSafeTimedSerializer(KEY, salt="ichos.google-flow")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
for problem in google.config_problems():
    log.warning("Google sign-in not ready: %s", problem)


@app.middleware("http")
async def headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    return response


def unsign(serializer, value, max_age):
    try:
        return serializer.loads(value or "", max_age=max_age)
    except BadSignature:  # includes expired
        return None


def signed_in(request):
    """The email, if the session is valid and still on the allowlist."""
    email = unsign(sessions, request.cookies.get(SESSION), SESSION_DAYS * 86400)
    return email if google.is_allowed(email) else None


def safe_next(target):
    """Only a path on this site, never another website."""
    ok = (target.startswith("/") and not target.startswith(("//", "/auth/"))
          and "\\" not in target and target.isprintable())
    return target if ok else "/"


def to_login(error):
    response = RedirectResponse(f"/auth/login?error={error}", 303)
    response.delete_cookie(FLOW, path=FLOW_PATH, secure=True, httponly=True, samesite="lax")
    return response


@app.get("/auth/check")
def check(request: Request):
    return Response(status_code=204 if signed_in(request) else 401)


@app.get("/auth/me")
def me(request: Request):
    email = signed_in(request)
    return JSONResponse({"email": email}, 200 if email else 401)


@app.get("/auth/login", response_class=HTMLResponse)
def login(request: Request, error: str = "", next: str = "/"):
    if signed_in(request):
        return RedirectResponse(safe_next(next), 303)
    if not google.is_configured():
        error = "not_configured"
    message = f'<p role="alert">{html.escape(ERRORS.get(error, ERRORS["failed"]))}</p>' if error else ""
    page = (Path(__file__).parent / "static/login.html").read_text()
    return page.replace("{{MESSAGE}}", message).replace("{{NEXT}}", quote(safe_next(next), safe=""))


@app.get("/auth/google")
def start(next: str = "/"):
    if not google.is_configured():
        return to_login("not_configured")
    flow, url = google.begin_flow()
    response = RedirectResponse(url, 303)
    response.set_cookie(FLOW, flows.dumps({**flow, "next": safe_next(next)}), max_age=google.FLOW_TTL,
                        path=FLOW_PATH, secure=True, httponly=True, samesite="lax")
    return response


@app.get("/auth/google/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = ""):
    ip = request.headers.get("x-real-ip", "unknown")  # set by nginx
    flow = unsign(flows, request.cookies.get(FLOW), google.FLOW_TTL)
    # State must match this browser's cookie, or someone could finish *their* login in *your* browser.
    if not flow or not google.state_matches(flow, state):
        return to_login("expired")
    if error or not code:
        return to_login("denied" if error else "failed")
    try:
        email = google.complete_flow(code, flow)
    except google.GoogleAuthError as e:
        log.warning("sign-in refused (%s) from %s: %s", e.code, ip, e)
        return to_login(e.code)
    log.info("sign-in: %s from %s", email, ip)
    response = RedirectResponse(flow["next"], 303)
    response.delete_cookie(FLOW, path=FLOW_PATH, secure=True, httponly=True, samesite="lax")
    response.set_cookie(SESSION, sessions.dumps(email), max_age=SESSION_DAYS * 86400,
                        path="/", secure=True, httponly=True, samesite="lax")
    return response


@app.post("/auth/logout", status_code=204)
def logout(response: Response):
    response.delete_cookie(SESSION, path="/", secure=True, httponly=True, samesite="lax")
