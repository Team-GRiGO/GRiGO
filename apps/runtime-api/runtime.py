from typing import Literal
from secrets import token_urlsafe
from fastapi import HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from packages.sitespec import ExistingPage, B, Landing, Strict
from packages.local import db, get, put, app_for

app = app_for("runtime")
Provider = Literal["kakao", "naver"]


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


sessions = {}
states = {}


@app.get("/sites/{siteId}", response_model=Public, response_model_exclude_none=True)
def public(siteId: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with db() as c:
        active = get(c, siteId, "active", "current")
    if active:
        return active
    if siteId != B["siteId"]:
        raise HTTPException(404)
    return dict(siteId=siteId, releaseId="v1", spec=B["current"])


@app.get("/auth/{provider}/start", response_class=RedirectResponse, status_code=307)
def start(provider: Provider, deny: bool = False):
    state = token_urlsafe()
    states[state] = provider
    res = RedirectResponse(f"/auth/{provider}/callback?state={state}&deny={int(deny)}")
    res.set_cookie("mock_state", state, httponly=True, samesite="lax", max_age=120)
    return res


@app.get("/auth/{provider}/callback", response_class=RedirectResponse, status_code=307)
def callback(provider: Provider, state: str, request: Request, deny: bool = False):
    if (
        request.cookies.get("mock_state") != state
        or states.pop(state, None) != provider
    ):
        raise HTTPException(400, "invalid state")
    res = RedirectResponse(
        "http://127.0.0.1:3001/?site=founder-b" + ("&denied=1" if deny else "")
    )
    res.delete_cookie("mock_state")
    if not deny:
        sid = token_urlsafe()
        sessions[sid] = dict(
            memberId="mock-" + provider, provider=provider, siteId=B["siteId"]
        )
        res.set_cookie("mock_student", sid, httponly=True, samesite="lax")
    return res


@app.get("/auth/me", response_model=Member | Guest)
def me(request: Request):
    return sessions.get(request.cookies.get("mock_student"), {})


@app.post("/auth/logout", response_model=dict[str, bool])
def logout(request: Request, response: Response):
    sessions.pop(request.cookies.get("mock_student"), None)
    response.delete_cookie("mock_student")
    return {"ok": True}
