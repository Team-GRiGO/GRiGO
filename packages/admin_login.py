"""ID and password login for the GRiGO operations team, apart from founder OAuth.

Print an account entry: python -m packages.admin_login <id> <admin|viewer>
"""

import logging
import re
import sys
from asyncio import Semaphore
from datetime import UTC, datetime
from getpass import getpass
from hashlib import scrypt
from ipaddress import ip_address
from os import getenv
from secrets import compare_digest, token_bytes, token_urlsafe
from time import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import Field

from packages import admin_cognito
from packages.login import SESSION_TTL, digest, login_store
from packages.oauth import real_login
from packages.sitespec import Strict

COOKIE = "grigo_admin"
COOKIE_PATH = "/v1/admin"
LOCK_TTL = 900
ACCOUNT_LIMIT = 5
ADDRESS_LIMIT = 20
MIN_PASSWORD = 12
ENTRY = re.compile(r"([a-z0-9._-]{3,32}):(admin|viewer):([0-9a-f]{32}):([0-9a-f]{64})")

# shortcut: later logins wait in line with no limit on the line, limit requests at
# the proxy when it can tell visitors apart.
CHECKS = Semaphore(2)


class NoEcho(APIRoute):
    """FastAPI repeats the input in a 422, and here that is a password."""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def safe(request):
            try:
                return await handle(request)
            except RequestValidationError:
                raise HTTPException(
                    422, "Invalid login request", headers={"Cache-Control": "no-store"}
                ) from None

        return safe


router = APIRouter(prefix=COOKIE_PATH, route_class=NoEcho)


class Credentials(Strict):
    id: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class Operator(Strict):
    userId: str
    role: Literal["admin", "viewer"]


def hashed(password, salt):
    # 16 MB each. p=5 makes up for the small n (OWASP password storage guidance).
    return scrypt(password.encode(), salt=salt, n=2**14, r=8, p=5, dklen=32)


def accounts():
    """GRIGO_ADMIN_ACCOUNTS as {id: match}. Nobody can log in when it is empty."""
    entries = [e.strip() for e in getenv("GRIGO_ADMIN_ACCOUNTS", "").split(",")]
    found = [ENTRY.fullmatch(e) for e in entries if e]
    if None in found or len({m[1] for m in found}) != len(found):
        raise HTTPException(503, "Invalid GRIGO_ADMIN_ACCOUNTS")
    return {m[1]: m for m in found}


def operator(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    sid = request.cookies.get(COOKIE)
    if admin_cognito.enabled():
        if not sid:
            raise HTTPException(401, "Login required")
        user = admin_cognito.session_subject(
            sid or "", active=request.headers.get("X-GRIGO-Background") != "1"
        )
        return Operator(userId=user, role="admin")
    if real_login(True) or getenv("GRIGO_ADMIN_AUTH_MODE"):
        raise HTTPException(401, "Login required")
    row = None
    if sid:
        with login_store() as conn:
            row = conn.execute(
                "SELECT value FROM logins WHERE site='admin' AND kind='session' AND id=?",
                (digest(sid),),
            ).fetchone()
    user, _, entry = row[0].partition(":") if row else ("", "", "")
    account = accounts().get(user)
    # A changed password or role, or a removed account, ends its sessions.
    if not account or digest(account[0]) != entry:
        raise HTTPException(401, "Login required")
    return Operator(userId=user, role=account[2])


def mfa_until(request: Request):
    """Until when the login of operator() counts as recent MFA. Passwords alone never do."""
    if not admin_cognito.enabled():
        return None
    expires = admin_cognito.mfa_expiry(request.cookies.get(COOKIE, ""))
    return None if expires is None else datetime.fromtimestamp(expires, UTC)


def limits(request, user):
    """What failures are counted by, and how many are allowed."""
    keys = {digest("account:" + user): ACCOUNT_LIMIT}
    address = request.client.host if request.client else ""
    try:
        # Loopback means the proxy did not pass the address on: one count for everybody.
        known = not ip_address(address).is_loopback
    except ValueError:
        known = False
    if known:
        keys[digest("address:" + address)] = ADDRESS_LIMIT
    return keys


@router.post(
    "/login",
    response_model=Operator,
    responses={
        401: {"description": "Wrong ID or password"},
        422: {"description": "Invalid login request"},
        429: {"description": "Too many failures"},
    },
)
async def login(body: Credentials, request: Request, response: Response):
    if real_login(True) or getenv("GRIGO_ADMIN_AUTH_MODE"):
        raise HTTPException(401, "Use operator single sign-on")
    # Hashing is slow on purpose. Wait here, not in the threads other requests share.
    async with CHECKS:
        return await run_in_threadpool(check, body, request, response)


def check(body, request, response):
    response.headers["Cache-Control"] = "no-store"
    account = accounts().get(body.id)
    log = logging.getLogger(__name__)
    # Never log an unknown ID: people type passwords into that field.
    name = body.id if account else "unknown"
    keys = limits(request, body.id)
    attempt = token_urlsafe()
    with login_store() as conn:
        for key, limit in keys.items():
            failures = conn.execute(
                "SELECT count(*) FROM logins WHERE site='admin' AND kind='attempt' AND value=?",
                (key,),
            ).fetchone()[0]
            if failures >= limit:
                log.warning("ADMIN_LOGIN result=limited account=%s", name)
                raise HTTPException(
                    429, "Too many attempts", headers={"Retry-After": str(LOCK_TTL)}
                )
        # Count it before checking, so parallel guesses cannot pass the limit.
        for n, key in enumerate(keys):
            conn.execute(
                "INSERT INTO logins VALUES ('admin', 'attempt', ?, '', ?, ?)",
                (f"{attempt}:{n}", key, int(time()) + LOCK_TTL),
            )
    # An unknown ID costs the same time as a wrong password.
    salt, expected = (account[3], account[4]) if account else ("00" * 16, "00" * 32)
    if not compare_digest(
        hashed(body.password, bytes.fromhex(salt)), bytes.fromhex(expected)
    ):
        log.warning("ADMIN_LOGIN result=failed account=%s", name)
        raise HTTPException(401, "Wrong ID or password")
    sid = token_urlsafe()
    with login_store() as conn:
        # The account starts over. Other failures from this address still count.
        conn.execute(
            "DELETE FROM logins WHERE site='admin' AND kind='attempt' AND (value=? OR id LIKE ?)",
            (digest("account:" + body.id), attempt + ":%"),
        )
        conn.execute(
            "INSERT INTO logins VALUES ('admin', 'session', ?, '', ?, ?)",
            (
                digest(sid),
                f"{body.id}:{digest(account[0])}",
                int(time()) + SESSION_TTL,
            ),
        )
    log.warning("ADMIN_LOGIN result=ok account=%s", name)
    response.set_cookie(
        COOKIE,
        sid,
        max_age=SESSION_TTL,
        path=COOKIE_PATH,
        httponly=True,
        secure=real_login(True),
        samesite="strict",
    )
    return Operator(userId=body.id, role=account[2])


@router.get("/cognito/start")
def cognito_start():
    return admin_cognito.start()


@router.get("/cognito/callback")
def cognito_callback(request: Request):
    return admin_cognito.finish(request, COOKIE, COOKIE_PATH)


@router.post("/logout", response_model=dict[str, bool])
def logout(request: Request, response: Response):
    with login_store() as conn:
        conn.execute(
            "DELETE FROM logins WHERE site='admin' AND kind IN ('session', 'cognito-session', 'cognito-mfa') AND id=?",
            (digest(request.cookies.get(COOKIE, "")),),
        )
    response.delete_cookie(
        COOKIE,
        path=COOKIE_PATH,
        httponly=True,
        secure=admin_cognito.enabled() or real_login(True),
        samesite="strict",
    )
    return {"ok": True}


def entry(user, role, password):
    if len(password) < MIN_PASSWORD:
        raise SystemExit(f"Use at least {MIN_PASSWORD} characters")
    salt = token_bytes(16)
    text = f"{user}:{role}:{salt.hex()}:{hashed(password, salt).hex()}"
    if not ENTRY.fullmatch(text):
        raise SystemExit("ID: 3-32 of a-z 0-9 . _ -   Role: admin or viewer")
    return text


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    secret = getpass("Password: ")
    if secret != getpass("Again: "):
        raise SystemExit("Passwords differ")
    print(entry(sys.argv[1], sys.argv[2], secret))
