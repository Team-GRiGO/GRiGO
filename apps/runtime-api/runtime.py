import os
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from packages import booking, customers, section_images
from packages.forms import (
    Submission,
    accepting,
    form_store,
    form_version,
    receive,
    static_cors_headers,
    static_origin_allowed,
    submission_site_id,
)
from packages.local import app_for, db, get, trial_available
from packages.login import login_router, member_session
from packages.modules import sender_of
from packages.sitespec import B, ExistingPage, Page, Strict
from packages.visits import Event, collecting, live_page, record, split, visit_store

app = app_for("runtime")
app.include_router(login_router(founder=False))


@app.middleware("http")
async def static_submissions_cors(request: Request, call_next):
    from starlette.concurrency import run_in_threadpool

    origin = request.headers.get("origin")
    sub_site = submission_site_id(request.url.path)
    if sub_site and origin and await run_in_threadpool(static_origin_allowed, sub_site, origin):
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=static_cors_headers(origin, preflight=True))
        response = await call_next(request)
        for k, v in static_cors_headers(origin).items():
            response.headers[k] = v
        if "access-control-allow-credentials" in response.headers:
            del response.headers["access-control-allow-credentials"]
        return response
    return await call_next(request)


class Public(Strict):
    siteId: str
    releaseId: str
    spec: Page | ExistingPage
    # Whether the page may send events. Left out where they cannot be stored.
    collect: bool | None = None
    # Send it back with the answers. Left out while the site takes none.
    formVersion: str | None = None
    # Whether visitors can sign in here. Left out while they cannot.
    login: Literal[True] | None = None


class Accepted(Strict):
    submissionId: str
    receivedAt: datetime


class Maintenance(Strict):
    errorCode: Literal["SITE_UNPUBLISHED"] = "SITE_UNPUBLISHED"


class PageLink(Strict):
    path: str
    title: str


class PublishedPage(Public):
    pages: list[PageLink]


host_router = APIRouter()


def _split_flags(active, *, home=True):
    """Read feature switches after closing the delivery transaction and its site lock."""
    from packages.split_runtime import configured

    site = active["siteId"]
    if home and configured("visits", owner=False):
        with visit_store("runtime", site=site) as visits:
            active["collect"] = collecting(visits, site)
    if home and active["spec"].get("form"):
        from packages.split_forms import public_version

        active["formVersion"] = public_version(site, active)
    active["login"] = customers.accepting(None, site) or None
    return active


def _maintenance():
    return JSONResponse(
        Maintenance().model_dump(), status_code=503, headers={"Cache-Control": "no-store"},
    )


def _split_page(path, **address):
    from packages.split_delivery import page

    result = page(**address)
    if result is None:
        return _maintenance()
    active, pages = result
    if path:
        spec = next((p["spec"] for p in pages if p["path"] == path), None)
        if spec is None:
            raise HTTPException(404)
        active["spec"] = spec
    return PublishedPage(
        **_split_flags(active, home=not path),
        pages=[PageLink(path=p["path"], title=p["title"]) for p in pages],
    )


@host_router.get("/sites/{siteId}/pages", response_model=PublishedPage, response_model_exclude_none=True)
@host_router.get("/sites/{siteId}/pages/{path}", response_model=PublishedPage, response_model_exclude_none=True)
def split_page(siteId: str, response: Response, path: str = ""):
    """Read the delivered public generation even before choosing a host name."""
    if not split():
        raise HTTPException(404)
    response.headers["Cache-Control"] = "private, no-store"
    return _split_page(path, site=siteId)


@host_router.get("/hosts/{slug}", response_model=PublishedPage, response_model_exclude_none=True)
@host_router.get("/hosts/{slug}/{path}", response_model=PublishedPage, response_model_exclude_none=True)
def published_page(slug: str, response: Response, path: str = ""):
    """Read the address, navigation and page from one published generation."""
    from packages.domains import published_pages, resolve

    response.headers["Cache-Control"] = "private, no-store"
    if split():
        return _split_page(path, slug=slug)
    with db("runtime") as conn:
        site = resolve(conn, slug)
        if not site:
            raise HTTPException(404)
        if get(conn, site, "publication", "reopenUntil") is not None:
            return JSONResponse(
                Maintenance().model_dump(),
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
        active = get(conn, site, "active", "current")
        if not active:
            raise HTTPException(404)
        pages = published_pages(conn, site)
        spec = active["spec"]
        if path:
            spec = next((page["spec"] for page in pages if page["path"] == path), None)
            if spec is None:
                raise HTTPException(404)
        form = spec.get("form") if not path else None
        return PublishedPage(
            formVersion=form_version(form) if form and accepting(conn, site) else None,
            login=customers.accepting(conn, site) or None,
            siteId=site,
            releaseId=active["releaseId"],
            spec=spec,
            collect=collecting(conn, site),
            pages=[PageLink(path=p["path"], title=p["title"]) for p in pages],
        )


app.include_router(host_router)

if trial_available("GRIGO_TRIAL_CONNECTIONS", "packages.trial_integration_api"):
    from packages.trial_integration_api import visitor as connections

    app.include_router(connections)


IMAGE_HEADERS = {"ETag": {"schema": {"type": "string"}, "description": "Quoted WebP digest"}}


@app.get(
    "/sites/{siteId}/images/{assetId}",
    response_class=Response,
    responses={
        200: {**section_images.WEBP, "headers": IMAGE_HEADERS},
        304: {"description": "Public image unchanged", "headers": IMAGE_HEADERS},
        404: {"description": "Image not in the current public release or unavailable"},
    },
)
def published_image(siteId: str, assetId: str, if_none_match: str = Header(default="")):
    """Only photos referenced by the current public generation are visible."""
    from packages.domains import published_pages

    if split():
        from packages.split_images import serve

        return serve(siteId, assetId, if_none_match)
    with db("runtime", read_only=True) as conn:
        active = live_page(conn, siteId)
        if not active:
            raise HTTPException(404)
        pages = published_pages(conn, siteId)
        if assetId not in section_images.selected(active["spec"], *(p["spec"] for p in pages)):
            raise HTTPException(404)
        digest = section_images.image_digest(conn, siteId, assetId)
    return section_images.serve(siteId, assetId, digest, if_none_match=if_none_match)


@app.get(
    "/sites/{siteId}",
    response_model=Public,
    response_model_exclude_none=True,
    responses={503: {"model": Maintenance}, 404: {"description": "No public release"}},
)
def public(siteId: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if split():
        from packages import split_delivery

        if split_delivery.enabled():
            delivered = split_delivery.page(site=siteId)
            return _split_flags(delivered[0]) if delivered else _maintenance()
    with db("runtime") as c:
        if os.getenv("GRIGO_SPLIT_DB_TEST") == "1":
            target = os.getenv("GRIGO_RUNTIME_TARGET", "live")
            configured = c.execute("SELECT target FROM grigo_delivery.environment WHERE singleton=true").fetchone()
            if not configured or configured[0] != target:
                raise HTTPException(503, "Runtime environment mismatch")
            row = c.execute(
                "SELECT release_id,spec,reopen_until FROM grigo_delivery.active "
                "WHERE site_id=? AND (generation>0 OR reopen_until IS NOT NULL)",
                (siteId,),
            ).fetchone()
            if row and row[2] is not None:
                return JSONResponse(
                    Maintenance().model_dump(), status_code=503, headers={"Cache-Control": "no-store"}
                )
            active = {"siteId": siteId, "releaseId": row[0], "spec": row[1]} if row else None
            if active:
                return _split_flags(active)
        else:
            if get(c, siteId, "publication", "reopenUntil") is not None:
                return JSONResponse(
                    Maintenance().model_dump(),
                    status_code=503,
                    headers={"Cache-Control": "no-store"},
                )
            active = live_page(c, siteId)
            if active:
                active["collect"] = collecting(c, siteId)
                form = active["spec"].get("form")
                if form and accepting(c, siteId):
                    active["formVersion"] = form_version(form)
        login = customers.accepting(c, siteId) or None
    if active:
        active["login"] = login
        return active
    if siteId != B["siteId"]:
        raise HTTPException(404)
    return {"siteId": siteId, "releaseId": "v1", "spec": B["current"], "login": login}


@app.post(
    "/sites/{siteId}/events",
    status_code=204,
    responses={
        403: {"description": "Collection is off"},
        404: {"description": "No public release"},
        409: {"description": "The page changed after this visitor opened it"},
        429: {"description": "Daily event limit reached"},
        501: {"description": "Split visit storage is not configured"},
        503: {"description": "Visit storage unavailable"},
    },
)
def events(siteId: str, event: Event):
    """Store one visit, seen block or button click. The server sets the time."""
    with visit_store("runtime", site=siteId) as c:
        record(c, siteId, event)


@app.post(
    "/sites/{siteId}/submissions",
    status_code=201,
    response_model=Accepted,
    responses={
        403: {"description": "The founder closed the form"},
        404: {"description": "No public page with a form"},
        409: {"description": "The form changed, or the key was used for other answers"},
        422: {"description": "Invalid request, or detail.fields with a message for each wrong answer"},
        429: {"description": "Too many submissions from this visitor or on this site today"},
        501: {"description": "Dedicated forms connection not configured in split DB test mode"},
        503: {"description": "Forms unavailable or split database configuration mismatch"},
    },
)
def submit(
    siteId: str,
    body: Submission,
    request: Request,
    idempotency_key: str = Header(min_length=1, max_length=100),
):
    """Store one application. Sending the same key and answers again returns the first result."""
    if split():
        from packages import split_forms

        return split_forms.submit(siteId, idempotency_key, body, sender_of(request))
    with form_store("runtime") as c:
        return receive(c, siteId, idempotency_key, body, sender_of(request))


class OfferedSession(Strict):
    sessionId: str
    sessionVersion: str
    title: str
    startsAt: datetime
    endsAt: datetime
    closesAt: datetime
    cancelUntil: datetime
    left: int


class Offered(Strict):
    open: bool
    sessions: list[OfferedSession]


class Booked(Strict):
    bookingId: str
    bookedAt: datetime
    status: Literal["confirmed", "cancelled"]
    cancelledAt: datetime | None
    sessionId: str
    # As it was when booked.
    title: str
    startsAt: datetime
    endsAt: datetime
    cancelUntil: datetime
    name: str
    phone: str


class BookedList(Strict):
    items: list[Booked]
    # Send it as before to get the older ones. Null on the last page.
    next: str | None


def booking_ready():
    booking.ready(owner=False)


def signed_in(siteId: str, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    member = member_session(request, siteId)
    if not member:
        raise HTTPException(401, "Login required")
    return member.memberId


MemberId = Annotated[str, Depends(signed_in)]
LOGIN = {401: {"description": "Not signed in to this site"}}
booking_router = APIRouter(
    prefix="/sites/{siteId}",
    dependencies=[Depends(booking_ready)],
    responses={501: {"description": "Booking storage not configured in split DB test mode"}},
)


@booking_router.get("/booking", response_model=Offered, responses={404: {"description": "No public page"}})
def offered(siteId: str, response: Response):
    """The sessions a visitor can choose from, with the seats left."""
    response.headers["Cache-Control"] = "no-store"
    with booking.booking_store("runtime", site=siteId) as c:
        return booking.offered(c, siteId)


@booking_router.post(
    "/bookings",
    status_code=201,
    response_model=Booked,
    responses={
        **LOGIN,
        403: {"description": "The founder closed booking"},
        404: {"description": "No public page or no such session"},
        409: {"description": "SESSION_FULL, SESSION_CLOSED, SESSION_CHANGED, ALREADY_BOOKED, "
                             "or the key was used for another booking"},
        422: {"description": "Invalid request, or detail.fields with a message for each wrong answer"},
        429: {"description": "Too many bookings from this member"},
    },
)
def reserve(
    siteId: str,
    body: booking.Reservation,
    member: MemberId,
    idempotency_key: str = Header(min_length=1, max_length=100),
):
    """Take one seat. Sending the same key and answers again returns the first booking."""
    with booking.booking_store("runtime", site=siteId, member=member) as c:
        return booking.reserve(c, siteId, member, idempotency_key, body)


@booking_router.get(
    "/bookings", response_model=BookedList, responses={**LOGIN, 404: {"description": "Unknown before"}}
)
def my_bookings(siteId: str, member: MemberId, before: str | None = None):
    """The member's own bookings, the newest first. Its name and phone can fill in the next one."""
    with booking.booking_store("runtime", site=siteId, member=member) as c:
        return booking.listing(c, siteId, before, member)


@booking_router.post(
    "/bookings/{bookingId}/cancel",
    response_model=Booked,
    responses={
        **LOGIN,
        404: {"description": "Not a booking of this member"},
        409: {"description": "CANCEL_CLOSED: past the time it could be cancelled"},
    },
)
def cancel(siteId: str, bookingId: str, member: MemberId):
    """Give the seat back. Repeating it returns the same cancelled booking."""
    with booking.booking_store("runtime", site=siteId, member=member) as c:
        return booking.cancel(c, siteId, member, bookingId)


app.include_router(booking_router)

if trial_available("GRIGO_TRIAL_PAYMENTS", "packages.trial_checkout"):
    from packages.trial_checkout import checkout

    app.include_router(checkout)
