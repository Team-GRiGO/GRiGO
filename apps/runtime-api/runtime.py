from contextlib import contextmanager
from hashlib import sha256
from os import getenv
from secrets import compare_digest, token_urlsafe
from time import time
from typing import Literal
from uuid import uuid4

import oauth
from fastapi import HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from packages.local import app_for, db, get, put
from packages.sitespec import B, ExistingPage, Landing, Strict

app = app_for("runtime")
Provider = Literal["kakao", "google", "naver"]


class Public(Strict):
    siteId: str
    releaseId: str
    spec: Landing | ExistingPage


class Member(Strict):
    memberId: str
    provider: Provider
    siteId: str


class Guest(Strict):
    pass


STATE_TTL = 300
SESSION_TTL = 8 * 3600
SITE = B["siteId"]


def digest(value):
    return sha256(value.encode()).hexdigest()


def login_key(value):
    mode = "oauth" if oauth.real_login() else "mock"
    return digest(mode + ":" + value)


def provider_enabled(provider: Provider):
    return provider != "naver" or getenv("GRIGO_ENABLE_NAVER") == "1"


@contextmanager
def login_store():
    with db() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS logins (
                site TEXT, kind TEXT, id TEXT, provider TEXT, value TEXT, expires INTEGER,
                PRIMARY KEY(site, kind, id)
            )"""
        )
        conn.execute("DELETE FROM logins WHERE expires <= ?", (int(time()),))
        yield conn


def set_cookie(response, name, value, ttl):
    response.set_cookie(
        name,
        value,
        httponly=True,
        secure=oauth.real_login(),
        samesite="lax",
        max_age=ttl,
    )


@app.get("/sites/{siteId}", response_model=Public, response_model_exclude_none=True)
def public(siteId: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with db() as c:
        active = get(c, siteId, "active", "current")
    if active:
        return active
    if siteId != B["siteId"]:
        raise HTTPException(404)
    return {"siteId": siteId, "releaseId": "v1", "spec": B["current"]}


@app.get("/auth/{provider}/start", response_class=RedirectResponse, status_code=307)
def start(provider: Provider, deny: bool = False):
    if not provider_enabled(provider):
        raise HTTPException(404, "Login provider disabled")
    state = token_urlsafe()
    browser = token_urlsafe()
    if oauth.real_login():
        oauth.origin("GRIGO_PUBLIC_ORIGIN")
        url = oauth.authorize(provider, state)
    else:
        url = f"/auth/{provider}/callback?state={state}&deny={int(deny)}"
    with login_store() as conn:
        conn.execute(
            "INSERT INTO logins VALUES (?, 'state', ?, ?, ?, ?)",
            (
                SITE,
                login_key(state),
                provider,
                digest(browser),
                int(time()) + STATE_TTL,
            ),
        )
    res = RedirectResponse(
        url, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    )
    set_cookie(res, "grigo_login", browser, STATE_TTL)
    return res


@app.get("/auth/{provider}/callback", response_class=RedirectResponse, status_code=307)
def callback(
    provider: Provider,
    request: Request,
    state: str,
    code: str = "",
    error: str = "",
    deny: bool = False,
):
    if not provider_enabled(provider):
        raise HTTPException(404, "Login provider disabled")
    real = oauth.real_login()
    with login_store() as conn:
        row = conn.execute(
            "SELECT value FROM logins WHERE site=? AND kind='state' AND id=? AND provider=?",
            (SITE, login_key(state), provider),
        ).fetchone()
        if not row or not compare_digest(
            row[0], digest(request.cookies.get("grigo_login", ""))
        ):
            raise HTTPException(400, "invalid state")
        conn.execute(
            "DELETE FROM logins WHERE site=? AND kind='state' AND id=?",
            (SITE, login_key(state)),
        )
    base = oauth.origin("GRIGO_PUBLIC_ORIGIN") if real else "http://127.0.0.1:3001"
    denied = error == "access_denied" if real else deny
    res = RedirectResponse(
        base + "/?site=" + SITE + ("&denied=1" if denied else ""),
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
    res.delete_cookie("grigo_login", secure=real, httponly=True)
    if denied:
        return res
    if real and (error or not code):
        raise HTTPException(400, "Login was not completed")
    identity = oauth.member_id(provider, code, state) if real else None
    sid = token_urlsafe()
    with login_store() as conn:
        member = "mock-" + provider
        if real:
            key = digest(provider + ":" + identity)
            member = get(conn, SITE, "member", key)
            if not member:
                member = uuid4().hex
                put(conn, SITE, "member", key, member)
        conn.execute(
            "DELETE FROM logins WHERE site=? AND kind='session' AND id=?",
            (SITE, login_key(request.cookies.get("grigo_student", ""))),
        )
        conn.execute(
            "INSERT INTO logins VALUES (?, 'session', ?, ?, ?, ?)",
            (SITE, login_key(sid), provider, member, int(time()) + SESSION_TTL),
        )
    set_cookie(res, "grigo_student", sid, SESSION_TTL)
    return res


@app.get("/auth/me", response_model=Member | Guest)
def me(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    sid = request.cookies.get("grigo_student")
    if not sid:
        return {}
    with login_store() as conn:
        row = conn.execute(
            "SELECT provider, value FROM logins WHERE site=? AND kind='session' AND id=?",
            (SITE, login_key(sid)),
        ).fetchone()
    if not row or not provider_enabled(row[0]):
        return {}
    return {"memberId": row[1], "provider": row[0], "siteId": SITE}


@app.post("/auth/logout", response_model=dict[str, bool])
def logout(request: Request, response: Response):
    with login_store() as conn:
        conn.execute(
            "DELETE FROM logins WHERE site=? AND kind='session' AND id=?",
            (SITE, login_key(request.cookies.get("grigo_student", ""))),
        )
    response.delete_cookie("grigo_student", secure=oauth.real_login(), httponly=True)
    return {"ok": True}
