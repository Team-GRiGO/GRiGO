import os
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from packages import (
    booking,
    catalog,
    customers,
    orders,
    page_links,
    section_images,
    voice,
)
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


class PublicContent(Strict):
    siteId: str
    releaseId: str
    spec: Page | ExistingPage
    # Whether the page may send events. Left out where they cannot be stored.
    collect: bool | None = None
    # Send it back with the answers. Left out while the site takes none.
    formVersion: str | None = None
    # Whether visitors can sign in here. Left out while they cannot.
    login: Literal[True] | None = None
    # Whether GET catalog has anything to show. Left out while it has not.
    catalog: Literal[True] | None = None


class RuntimePage(Strict):
    title: str
    path: str
    pageId: page_links.LinkID | None = None
    kind: page_links.Kind | None = None
    spec: Page


class Public(PublicContent):
    pages: list[RuntimePage] | None = None
    items: list[page_links.PublicItem] | None = None


class Accepted(Strict):
    submissionId: str
    receivedAt: datetime


class Maintenance(Strict):
    errorCode: Literal["SITE_UNPUBLISHED"] = "SITE_UNPUBLISHED"
    # Someone booked ahead, so visitors can still sign in to see or cancel it. Left out otherwise.
    bookings: Literal[True] | None = None


class PageLink(Strict):
    path: str
    title: str


    pageId: page_links.LinkID | None = None
    kind: page_links.Kind | None = None


class PublishedPage(PublicContent):
    pages: list[PageLink]
    item: page_links.PublicItem | None = None


host_router = APIRouter()


@host_router.get("/hosts/{slug}", response_model=PublishedPage, response_model_exclude_none=True)
@host_router.get("/hosts/{slug}/{path}", response_model=PublishedPage, response_model_exclude_none=True)
def published_page(slug: str, response: Response, path: str = "", item: page_links.LinkID | None = None):
    """Read the address, navigation and page from one published generation."""
    from packages.domains import published_pages, resolve

    response.headers["Cache-Control"] = "private, no-store"
    if split():
        raise HTTPException(503, "Host routing unavailable in split database test mode")
    with db("runtime", read_only=True) as conn:
        site = resolve(conn, slug)
        if not site:
            raise HTTPException(404)
        if get(conn, site, "publication", "reopenUntil") is not None:
            return JSONResponse(
                Maintenance().model_dump(exclude_none=True),
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
        active = get(conn, site, "active", "current")
        if not active:
            raise HTTPException(404)
        stored = published_pages(conn, site)
        spec = active["spec"]
        pages = page_links.visible_pages(spec, stored)
        selected = None
        if path:
            matched = next((page for page in stored if page["path"] == path), None)
            if matched is None:
                raise HTTPException(404)
            if matched.get("kind") == "detail":
                selected = next((entry for entry in page_links.live_entries(conn, site, matched) if entry["id"] == item), None)
                if not selected:
                    raise HTTPException(404)
            spec = page_links.expand(spec, matched)["spec"]
        if item and selected is None:
            raise HTTPException(404)
        form = spec.get("form") if not path else None
        return PublishedPage(
            formVersion=form_version(form) if form and accepting(conn, site) else None,
            login=customers.accepting(conn, site) or None,
            catalog=catalog.showing(conn, site) or None,
            siteId=site,
            releaseId=active["releaseId"],
            spec=spec,
            collect=collecting(conn, site),
            pages=[PageLink(path=p["path"], title=p["title"], pageId=p.get("pageId"), kind=p.get("kind"))
                   for p in pages],
            item=selected,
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
        404: {"description": "Image not in the current public release or catalog, or unavailable"},
    },
)
def published_image(siteId: str, assetId: str, if_none_match: str = Header(default="")):
    """Only photos of the current public generation and of shown catalog items are visible."""
    from packages.domains import published_pages

    if split():
        raise HTTPException(501, "Image delivery requires shared storage")
    with db("runtime", read_only=True, site=siteId) as conn:
        active = live_page(conn, siteId)
        if not active:
            raise HTTPException(404)
        pages = published_pages(conn, siteId)
        if (assetId not in section_images.selected(active["spec"], *(p["spec"] for p in pages))
                and assetId not in section_images.catalog_photos(conn, siteId, shown=True)):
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
    with db("runtime", read_only=True, site=siteId) as c:
        if os.getenv("GRIGO_SPLIT_DB_TEST") == "1":
            target = os.getenv("GRIGO_RUNTIME_TARGET", "live")
            configured = c.execute("SELECT target FROM grigo_delivery.environment WHERE singleton=true").fetchone()
            if not configured or configured[0] != target:
                raise HTTPException(503, "Runtime environment mismatch")
            row = c.execute("SELECT release_id,spec FROM grigo_delivery.active WHERE site_id=? AND generation>0", (siteId,)).fetchone()
            active = {"siteId": siteId, "releaseId": row[0], "spec": row[1]} if row else None
        else:
            if get(c, siteId, "publication", "reopenUntil") is not None:
                waiting = (customers.accepting(c, siteId) and booking.ahead(c, siteId)) or None
                return JSONResponse(
                    Maintenance(bookings=waiting).model_dump(exclude_none=True),
                    status_code=503,
                    headers={"Cache-Control": "no-store"},
                )
            active = live_page(c, siteId)
            if active:
                active["collect"] = collecting(c, siteId)
                active["catalog"] = catalog.showing(c, siteId) or None
                pages = get(c, siteId, "published-pages", "current") or []
                if page_links.managed(pages):
                    active["pages"] = page_links.visible_pages(active["spec"], pages)
                    entries = [e for page in pages for e in page_links.live_entries(c, siteId, page)]
                    if entries:
                        active["items"] = entries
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
        501: {"description": "Events unavailable in split DB test mode"},
    },
)
def events(siteId: str, event: Event):
    """Store one visit, seen block or button click. The server sets the time."""
    if split():
        raise HTTPException(501, "Events are unavailable in split DB test mode")
    with visit_store("runtime", siteId) as c:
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
        501: {"description": "Forms unavailable in split DB test mode"},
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
        raise HTTPException(501, "Forms are unavailable in split DB test mode")
    with form_store("runtime", siteId) as c:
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
    # Who cancelled it. Null while it is confirmed.
    cancelledBy: Literal["member", "founder"] | None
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
    if split():
        raise HTTPException(501, "Booking is unavailable in split DB test mode")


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
    responses={501: {"description": "Booking unavailable in split DB test mode"}},
)


@booking_router.get("/booking", response_model=Offered, responses={404: {"description": "No public page"}})
def offered(siteId: str, response: Response):
    """The sessions a visitor can choose from, with the seats left."""
    response.headers["Cache-Control"] = "no-store"
    with db("runtime", read_only=True, site=siteId) as c:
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
    with booking.booking_store("runtime", siteId) as c:
        return booking.reserve(c, siteId, member, idempotency_key, body)


@booking_router.get(
    "/bookings", response_model=BookedList, responses={**LOGIN, 404: {"description": "Unknown before"}}
)
def my_bookings(siteId: str, member: MemberId, before: str | None = None):
    """The member's own bookings, the newest first. Its name and phone can fill in the next one."""
    with booking.booking_store("runtime", siteId) as c:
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
    with booking.booking_store("runtime", siteId) as c:
        return booking.cancel(c, siteId, member, bookingId)


app.include_router(booking_router)


class CatalogItem(Strict):
    itemId: str
    name: str
    description: str
    price: int
    category: str | None
    # Served by GET images/{image}.
    image: str | None


class CatalogPage(Strict):
    items: list[CatalogItem]
    # How many match, over all pages.
    total: int
    # Send it as offset to get the following ones. Null on the last page.
    next: int | None
    categories: list[str]


def catalog_ready():
    if split():
        raise HTTPException(501, "The catalog is unavailable in split DB test mode")


catalog_router = APIRouter(
    prefix="/sites/{siteId}/catalog",
    dependencies=[Depends(catalog_ready)],
    responses={501: {"description": "Catalog unavailable in split DB test mode"}},
)
Price = Annotated[int | None, Query(ge=0, le=catalog.MAX_PRICE)]


def public_item(item):
    return {key: item[key] for key in CatalogItem.model_fields}


@catalog_router.get("", response_model=CatalogPage, responses={404: {"description": "No public page"}})
def search_catalog(
    siteId: str,
    response: Response,
    q: Annotated[str, Query(max_length=100)] = "",
    category: Annotated[str | None, Query(max_length=30)] = None,
    minPrice: Price = None,
    maxPrice: Price = None,
    sort: catalog.Order = "new",
    offset: Annotated[int, Query(ge=0, le=catalog.MOST)] = 0,
):
    """The shown items that meet every condition. Hidden items are never counted or returned."""
    response.headers["Cache-Control"] = "no-store"
    with db("runtime", read_only=True, site=siteId) as c:
        found = catalog.search(c, siteId, q=q, category=category, low=minPrice, high=maxPrice,
                               order=sort, offset=offset)
    return {**found, "items": [public_item(i) for i in found["items"]]}


@catalog_router.get(
    "/{itemId}", response_model=CatalogItem,
    responses={404: {"description": "No public page, or no such item to show"}},
)
def catalog_item(siteId: str, itemId: catalog.ItemID, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with db("runtime", read_only=True, site=siteId) as c:
        return public_item(catalog.detail(c, siteId, itemId))


app.include_router(catalog_router)


class ItemLeft(Strict):
    itemId: str
    left: int


class Ordering(Strict):
    open: bool
    # Items missing here are not for sale.
    items: list[ItemLeft]


class OrderedItem(Strict):
    itemId: str
    # As they were when ordered.
    name: str
    price: int
    quantity: int


class Ordered(Strict):
    orderId: str
    orderedAt: datetime
    # A waiting order holds its stock until then.
    expiresAt: datetime
    status: Literal["waiting", "cancelled", "expired"]
    cancelledAt: datetime | None
    items: list[OrderedItem]
    # Won, tax included. The server adds it up.
    total: int
    name: str
    phone: str


class OrderedList(Strict):
    items: list[Ordered]
    # Send it as before to get the older ones. Null on the last page.
    next: str | None


def ordering_ready():
    if split():
        raise HTTPException(501, "Orders are unavailable in split DB test mode")


ordering_router = APIRouter(
    prefix="/sites/{siteId}",
    dependencies=[Depends(ordering_ready)],
    responses={501: {"description": "Orders unavailable in split DB test mode"}},
)


@ordering_router.get("/ordering", response_model=Ordering, responses={404: {"description": "No public page"}})
def ordering(siteId: str, response: Response):
    """The items a visitor can order, with what is left of each."""
    response.headers["Cache-Control"] = "no-store"
    with db("runtime", read_only=True, site=siteId) as c:
        return orders.offered(c, siteId)


@ordering_router.post(
    "/orders",
    status_code=201,
    response_model=Ordered,
    responses={
        **LOGIN,
        403: {"description": "The founder closed ordering"},
        404: {"description": "No public page"},
        409: {"description": "ITEM_UNAVAILABLE, PRICE_CHANGED, OUT_OF_STOCK, or the key was used for another order"},
        422: {"description": "Invalid request, or detail.fields with a message for each wrong answer"},
        429: {"description": "Too many orders from this member"},
    },
)
def place_order(
    siteId: str,
    body: orders.OrderInput,
    member: MemberId,
    idempotency_key: str = Header(min_length=1, max_length=100),
):
    """Hold the stock for 30 minutes. Sending the same key and order again returns the first one. Takes no payment."""
    with orders.order_store("runtime", siteId) as c:
        return orders.place(c, siteId, member, idempotency_key, body)


@ordering_router.get(
    "/orders", response_model=OrderedList, responses={**LOGIN, 404: {"description": "Unknown before"}}
)
def my_orders(siteId: str, member: MemberId, before: str | None = None):
    """The member's own orders, the newest first."""
    with orders.order_store("runtime", siteId) as c:
        return orders.listing(c, siteId, member, before)


@ordering_router.post(
    "/orders/{orderId}/cancel",
    response_model=Ordered,
    responses={**LOGIN, 404: {"description": "Not an order of this member"}},
)
def cancel_order(siteId: str, orderId: str, member: MemberId):
    """Give the stock back. An order already cancelled or expired is returned as it is."""
    with orders.order_store("runtime", siteId) as c:
        return orders.cancel(c, siteId, member, orderId)


app.include_router(ordering_router)


class VoiceOffered(Strict):
    open: bool
    voiceVersion: str | None
    config: voice.VoiceConfig | None


class VoiceAccepted(Strict):
    entryId: str
    kind: Literal["review", "survey"]
    releaseId: str
    receivedAt: datetime
    refinementStatus: Literal["ready", "needs_review", "failed"]


def voice_ready():
    if split():
        raise HTTPException(501, "Voice is unavailable in split DB test mode")


voice_router = APIRouter(
    prefix="/sites/{siteId}",
    dependencies=[Depends(voice_ready)],
    responses={501: {"description": "Voice unavailable in split DB test mode"}},
)


@voice_router.get("/voice", response_model=VoiceOffered, responses={404: {"description": "No public page"}})
def voice_offered(siteId: str, response: Response):
    """Active survey/review settings for visitors."""
    response.headers["Cache-Control"] = "no-store"
    with db("runtime", read_only=True, site=siteId) as c:
        return voice.offered(c, siteId)


@voice_router.post(
    "/voice/entries",
    status_code=201,
    response_model=VoiceAccepted,
    responses={
        403: {"description": "Voice or this kind is closed"},
        404: {"description": "No public page"},
        409: {"description": "VOICE_CHANGED, or the key was used for another submission"},
        422: {"description": "Invalid request, or detail.fields with a message for each wrong answer"},
        429: {"description": "Too many voice submissions"},
    },
)
def submit_voice(
    siteId: str,
    body: voice.VoiceSubmission,
    request: Request,
    idempotency_key: str = Header(min_length=1, max_length=100),
):
    """Submit a survey response or review. Anonymous allowed; attaches memberId when signed in."""
    member = member_session(request, siteId)
    with voice.voice_store("runtime", siteId) as c:
        return voice.receive(
            c,
            siteId,
            idempotency_key,
            body,
            sender_of(request),
            member.memberId if member else None,
        )


app.include_router(voice_router)

if trial_available("GRIGO_TRIAL_PAYMENTS", "packages.trial_checkout"):
    from packages.trial_checkout import checkout

    app.include_router(checkout)
