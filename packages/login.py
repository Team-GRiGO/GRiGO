import logging
import re
from contextlib import contextmanager
from hashlib import sha256
from os import getenv
from secrets import compare_digest, token_urlsafe
from time import time
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse

from packages import booking, customers, oauth
from packages.conversions import login_started, login_succeeded
from packages.local import db, get, put
from packages.sitespec import Strict
from packages.workspaces import approved, assignment, ensure

StudentProvider = Literal["kakao", "google", "naver"]
FounderProvider = Literal["kakao", "google", "naver"]


class Founder(Strict):
    userId: str
    provider: FounderProvider
    name: str | None
    profileImageUrl: str | None
    siteId: str | None = None


class Member(Strict):
    memberId: str
    provider: StudentProvider
    siteId: str


class Guest(Strict):
    pass


STATE_TTL = 300
SESSION_TTL = 8 * 3600
SITE = r"^founder-(a|b|[0-9a-f]{32})$"


def digest(value):
    return sha256(value.encode()).hexdigest()


@contextmanager
def login_store(scope="control", site=None):
    with db(scope, site=site) as conn:
        if getenv("GRIGO_STORAGE") != "rds":
            conn.execute(
                """CREATE TABLE IF NOT EXISTS logins (
                    site TEXT, kind TEXT, id TEXT, provider TEXT, value TEXT, expires INTEGER,
                    PRIMARY KEY(site, kind, id)
                )"""
            )
        conn.execute("DELETE FROM logins WHERE expires <= ?", (int(time()),))
        yield conn


def resolve_identity(conn, site, provider, key):
    """Called after OAuth exchange under the shared transaction lock."""
    row = conn.execute(
        "SELECT user_id, provider FROM oauth_links WHERE site=? AND subject_key=?",
        (site, key),
    ).fetchone()
    # During the #135 rollback window either version can create a member.
    legacy = get(conn, site, "member", key)
    if row:
        user_id, linked = row
        if legacy is not None and legacy != user_id:
            raise HTTPException(403, "Member mapping mismatch")
        if linked is None:
            conn.execute(
                "UPDATE oauth_links SET provider=? WHERE site=? AND subject_key=? AND provider IS NULL",
                (provider, site, key),
            )
        elif linked != provider:
            raise HTTPException(403, "Login provider mismatch")
        if legacy is None:
            put(conn, site, "member", key, user_id)
        return user_id
    user_id = legacy or uuid4().hex
    conn.execute("INSERT INTO accounts(site,user_id) VALUES(?,?)", (site, user_id))
    conn.execute(
        "INSERT INTO oauth_links(site,subject_key,user_id,provider) VALUES(?,?,?,?)",
        (site, key, user_id, provider),
    )
    if legacy is None:
        put(conn, site, "member", key, user_id)
    return user_id


def provider_enabled(provider):
    return provider != "naver" or getenv("GRIGO_ENABLE_NAVER") == "1"


def mock_founder_site(provider):
    return "founder-b" if provider == "kakao" else "founder-a"


def founder_session(request: Request):
    sid = request.cookies.get("grigo_founder")
    if not sid:
        return None
    real = oauth.real_login(True)
    key = digest(("oauth:" if real else "mock:") + sid)
    with login_store() as conn:
        row = conn.execute(
            "SELECT value FROM logins WHERE site='studio' AND kind='session' AND id=?",
            (key,),
        ).fetchone()
    if not row:
        return None
    profile = Founder.model_validate_json(row[0])
    if not provider_enabled(profile.provider):
        return None
    if not real:
        # Sessions created before mock site selection used provider defaults.
        if profile.siteId is None:
            profile.siteId = mock_founder_site(profile.provider)
        return profile
    with db() as conn:
        profile.siteId = assignment(conn, profile.userId)
    return profile


def member_session(request: Request, site) -> Member | None:
    """The member of this site who sent the request. None when signed out or the founder closed login.

    Call it before opening another store: it opens its own, and two at once would wait for each other.
    """
    sid = request.cookies.get(f"grigo_student_{site}")
    if not sid:
        return None
    key = digest(("oauth:" if oauth.real_login() else "mock:") + sid)
    with login_store("runtime", site) as conn:
        row = conn.execute(
            "SELECT provider, value FROM logins WHERE site=? AND kind='session' AND id=?",
            (site, key),
        ).fetchone()
        if not row or not provider_enabled(row[0]) or not customers.accepting(conn, site):
            return None
    return Member(memberId=row[1], provider=row[0], siteId=site)


def ensure_site(request: Request, response: Response) -> Founder:
    """Return the caller's private workspace, creating it on first use.

    Nothing is public until the first release. Repeating the call is safe.
    """
    response.headers["Cache-Control"] = "no-store"
    profile = founder_session(request)
    if not profile:
        raise HTTPException(401, "Founder login required")
    if oauth.real_login(True) and not approved(profile.userId):
        raise HTTPException(403, "Approved team members only")
    if not profile.siteId:
        profile.siteId = ensure(profile.userId)
    return profile


def login_router(*, founder: bool):
    prefix = "/v1/auth" if founder else "/auth"
    router = APIRouter(prefix=prefix)
    Provider = FounderProvider if founder else StudentProvider
    web_origin = "GRIGO_STUDIO_ORIGIN" if founder else "GRIGO_PUBLIC_ORIGIN"

    if founder:
        router.post("/site")(ensure_site)

        def which():
            return "studio"
    else:
        # Without it, the demo site: its page was made before other sites had login.
        def which(site: str = Query(customers.DEMO, pattern=SITE)):
            return site

    Site = Annotated[str, Depends(which)]

    # One browser can be signed in to several sites at the same address.
    def login_cookie(site):
        return "grigo_founder_login" if founder else f"grigo_login_{site}"

    def session_cookie(site):
        return "grigo_founder" if founder else f"grigo_student_{site}"

    def real_login():
        return oauth.real_login(founder)

    def destination():
        if real_login():
            return oauth.origin(web_origin)
        return "http://127.0.0.1:3000" if founder else "http://127.0.0.1:3001"

    def login_key(value):
        mode = "oauth" if real_login() else "mock"
        return digest(mode + ":" + value)

    def set_cookie(response, name, value, ttl):
        response.set_cookie(
            name,
            value,
            httponly=True,
            secure=real_login(),
            samesite="lax",
            max_age=ttl,
        )

    @router.get("/{provider}/start", response_class=RedirectResponse, status_code=307)
    def start(
        provider: Provider,
        request: Request,
        site: Site,
        deny: bool = False,
        mock_site: Literal["founder-a", "founder-b"] | None = Query(
            None, include_in_schema=founder, description="Founder mock login only"
        ),
        entry: str | None = Query(
            None, include_in_schema=founder, description="landing counts the login attempt"
        ),
    ):
        if not provider_enabled(provider):
            raise HTTPException(404, "Login provider disabled")
        if mock_site and (not founder or real_login()):
            raise HTTPException(400, "Site selection requires founder mock login")
        state = token_urlsafe()
        if mock_site:
            # Bind the selection to the exact single-use state stored below.
            state = f"{mock_site}.{state}"
        if not founder:
            # Every site shares one registered callback, so the state says where to return.
            state = f"{site}.{state}"
        browser = token_urlsafe()
        if real_login():
            destination()
            url = oauth.authorize(provider, state, founder)
        else:
            url = f"{prefix}/{provider}/callback?state={state}&deny={int(deny)}"
        with login_store("control" if founder else "runtime", site) as conn:
            if not founder:
                try:  # a page opened before the founder closed it still has the button
                    customers.admit(conn, site, booking.ahead(conn, site))
                except HTTPException as exc:
                    return callback_failure(request, site, provider, exc, "closed")
            conn.execute(
                "INSERT INTO logins VALUES (?, 'state', ?, ?, ?, ?)",
                (
                    site,
                    login_key(state),
                    provider,
                    digest(browser),
                    int(time()) + STATE_TTL,
                ),
            )
            if founder and entry == "landing":
                # Outlives the state: the provider may answer just after it expires.
                login_started(conn, login_key(state), int(time()) + 2 * STATE_TTL, request)
        res = RedirectResponse(
            url, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
        )
        set_cookie(res, login_cookie(site), browser, STATE_TTL)
        return res

    def callback_failure(request, site, provider, error, reason):
        logging.getLogger(__name__).warning(
            "LOGIN_FAILED founder=%s provider=%s status=%s reason=%s",
            founder, provider, error.status_code, reason,
        )
        # Browser navigations need a safe retry page. API callers keep the original error.
        if "text/html" not in request.headers.get("accept", "").lower():
            raise error
        suffix = "/?loginError=1#login" if founder else f"/?site={site}&loginError=1"
        return RedirectResponse(
            destination() + suffix,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    @router.get(
        "/{provider}/callback", response_class=RedirectResponse, status_code=307
    )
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
        real = real_login()
        site = "studio"
        if not founder:
            # Not trusted until the whole state matches a stored one. Before that it only picks the page to retry on.
            site = state.partition(".")[0]
            if not re.fullmatch(SITE, site):
                site = customers.DEMO
        with login_store("control" if founder else "runtime", site) as conn:
            row = conn.execute(
                "SELECT value FROM logins WHERE site=? AND kind='state' AND id=? AND provider=?",
                (site, login_key(state), provider),
            ).fetchone()
            if not row or not compare_digest(
                row[0], digest(request.cookies.get(login_cookie(site), ""))
            ):
                return callback_failure(
                    request, site, provider, HTTPException(400, "invalid state"), "invalid_state"
                )
            conn.execute(
                "DELETE FROM logins WHERE site=? AND kind='state' AND id=?",
                (site, login_key(state)),
            )
            refused = None
            if not founder:
                try:  # the founder may have closed it since the start
                    customers.admit(conn, site, booking.ahead(conn, site))
                except HTTPException as exc:
                    refused = exc
        if refused:
            return callback_failure(request, site, provider, refused, "closed")
        base = destination()
        denied = error == "access_denied" if real else deny
        target = base + "/" if founder else base + "/?site=" + site
        if denied:
            target += "?denied=1" if founder else "&denied=1"
        res = RedirectResponse(
            target,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
        res.delete_cookie(login_cookie(site), secure=real, httponly=True)
        if denied:
            return res
        if real and (error or not code):
            return callback_failure(
                request, site, provider, HTTPException(400, "Login was not completed"), "incomplete"
            )
        if real:
            try:
                identity, name, photo = oauth.exchange(provider, code, state, founder)
            except HTTPException as exc:
                return callback_failure(request, site, provider, exc, "exchange_failed")
        else:
            name, photo = "Demo Founder", None
        sid = token_urlsafe()
        with login_store("control" if founder else "runtime", site) as conn:
            member = "mock-" + provider
            new = not real
            if real:
                key = digest(provider + ":" + identity)
                if getenv("GRIGO_STORAGE") == "rds":
                    existed = get(conn, site, "member", key) is not None or bool(
                        conn.execute(
                            "SELECT 1 FROM oauth_links WHERE site=? AND subject_key=?",
                            (site, key),
                        ).fetchone()
                    )
                    try:
                        member = resolve_identity(conn, site, provider, key)
                    except HTTPException as exc:
                        if exc.status_code != 403:
                            raise
                        return callback_failure(request, site, provider, exc, "identity_mismatch")
                    new = not existed
                else:
                    member = get(conn, site, "member", key)
                    if not member:
                        new = True
                        member = uuid4().hex
                        put(conn, site, "member", key, member)
            if founder:
                mock_site = None
                if not real:
                    default = mock_founder_site(provider)
                    mock_site = state.split(".", 1)[0] if "." in state else default
                    if mock_site != default:
                        member = f"{member}-{mock_site}"
                profile = Founder(
                    userId=member,
                    provider=provider,
                    name=name,
                    profileImageUrl=photo,
                    siteId=mock_site,
                )
                member = profile.model_dump_json()
            conn.execute(
                "DELETE FROM logins WHERE site=? AND kind='session' AND id=?",
                (site, login_key(request.cookies.get(session_cookie(site), ""))),
            )
            conn.execute(
                "INSERT INTO logins VALUES (?, 'session', ?, ?, ?, ?)",
                (site, login_key(sid), provider, member, int(time()) + SESSION_TTL),
            )
            if founder:
                login_succeeded(conn, login_key(state), profile, new=new, real=real)
        set_cookie(res, session_cookie(site), sid, SESSION_TTL)
        return res

    @router.get("/me", response_model=(Founder if founder else Member) | Guest)
    def me(request: Request, response: Response, site: Site):
        response.headers["Cache-Control"] = "no-store"
        if founder:
            return founder_session(request) or {}
        return member_session(request, site) or {}

    @router.post("/logout", response_model=dict[str, bool])
    def logout(request: Request, response: Response, site: Site):
        with login_store("control" if founder else "runtime", site) as conn:
            conn.execute(
                "DELETE FROM logins WHERE site=? AND kind='session' AND id=?",
                (site, login_key(request.cookies.get(session_cookie(site), ""))),
            )
        response.delete_cookie(session_cookie(site), secure=real_login(), httponly=True)
        return {"ok": True}

    return router
