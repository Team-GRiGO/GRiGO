import os
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from jobs import Caller, asking
from pydantic import Field

from packages import booking
from packages.local import once, owner
from packages.sitespec import B, Strict
from packages.visits import split


def ready():
    if split():
        raise HTTPException(501, "Booking is unavailable in split DB test mode")


router = APIRouter(
    prefix="/v1/sites/{siteId}",
    dependencies=[Depends(owner), Depends(ready)],
    responses={501: {"description": "Booking unavailable in split DB test mode"}},
)


class BookingSwitch(Strict):
    open: bool


class Session(Strict):
    sessionId: str
    sessionVersion: str
    title: str
    startsAt: datetime
    endsAt: datetime
    closesAt: datetime
    cancelUntil: datetime
    capacity: int
    booked: int
    open: bool


class SessionRequest(Strict):
    request: str = Field(min_length=1, max_length=2000)


class ProposedSession(Strict):
    # Empty or null where the founder did not say it, to fill in before saving.
    title: str
    startsAt: datetime
    endsAt: datetime | None
    capacity: int | None
    # Null: until it starts.
    closesAt: datetime | None
    cancelUntil: datetime | None


class SessionProposal(Strict):
    sessions: list[ProposedSession]
    # What was left out or is missing, for the founder to read.
    reason: str | None


class Booking(Strict):
    bookingId: str
    bookedAt: datetime
    status: Literal["confirmed", "cancelled"]
    cancelledAt: datetime | None
    # Who cancelled it. Null while it is confirmed.
    cancelledBy: Literal["member", "founder"] | None
    sessionId: str
    # As the visitor booked it.
    title: str
    startsAt: datetime
    endsAt: datetime
    cancelUntil: datetime
    name: str
    phone: str


class BookingList(Strict):
    items: list[Booking]
    # Send it as before to get the older ones. Null on the last page.
    next: str | None


@router.get("/booking", response_model=BookingSwitch)
def switch(siteId: str):
    with booking.booking_store() as conn:
        return {"open": booking.accepting(conn, siteId)}


@router.post(
    "/booking",
    response_model=BookingSwitch,
    responses={
        409: {"description": "LOGIN_CLOSED: open visitor login first"},
        503: {"description": "This server may not take bookings yet"},
    },
)
def update_switch(siteId: str, body: BookingSwitch):
    """Open or close booking at once. Closing keeps the bookings, and visitors can still cancel."""
    if body.open and not booking.enabled():
        raise HTTPException(503, "Booking is not ready on this server")
    with booking.booking_store() as conn:
        booking.set_open(conn, siteId, body.open)
    return body


@router.post(
    "/booking/proposal",
    response_model=SessionProposal,
    responses={
        429: {"description": "Too many requests now or today"},
        502: {"description": "The AI gave no usable times"},
    },
)
def propose_sessions(siteId: str, body: SessionRequest, caller: Caller):
    """Sessions read from the founder's words, to check and save one by one. Nothing is stored."""
    if siteId == B["siteId"]:
        raise HTTPException(403)
    if os.getenv("GRIGO_ROLE") == "be1":
        raise HTTPException(502, "The AI is off on this server")
    from workers.ai.provider import usage_task
    from workers.ai.sessions import write_sessions

    try:
        # Shares the daily limit of form proposals.
        with asking(siteId, "-forms", caller), usage_task(site_id=siteId):
            return write_sessions(body.request)
    except HTTPException:
        raise
    except Exception:
        # The provider already logged why, without the request.
        raise HTTPException(502, "The proposal is unavailable") from None


@router.get("/booking/sessions", response_model=list[Session])
def sessions(siteId: str):
    """The sessions that have not started, the nearest first."""
    with booking.booking_store() as conn:
        return booking.sessions(conn, siteId)


@router.post(
    "/booking/sessions",
    status_code=201,
    response_model=Session,
    responses={409: {"description": "SESSION_LIMIT, or the key was used for another session"}},
)
def create_session(
    siteId: str, body: booking.SessionInput, idempotency_key: str = Header(min_length=1, max_length=100)
):
    with booking.booking_store() as conn:
        return once(conn, siteId, "booking-session", idempotency_key, body.model_dump(mode="json"),
                    lambda _: booking.save(conn, siteId, body))


@router.post(
    "/booking/sessions/{sessionId}",
    response_model=Session,
    responses={
        404: {"description": "Unknown session"},
        409: {"description": "CAPACITY_BELOW_BOOKED, or SESSION_BOOKED: title, times and cancelUntil are "
                             "fixed while someone holds a seat"},
    },
)
def update_session(siteId: str, sessionId: str, body: booking.SessionInput):
    """Replace every value of the session."""
    with booking.booking_store() as conn:
        return booking.save(conn, siteId, body, sessionId)


@router.get("/bookings", response_model=BookingList, responses={404: {"description": "Unknown before"}})
def bookings(siteId: str, before: str | None = None):
    with booking.booking_store() as conn:
        return booking.listing(conn, siteId, before)


@router.post(
    "/bookings/{bookingId}/cancel",
    response_model=Booking,
    responses={404: {"description": "Unknown booking"}, 409: {"description": "SESSION_STARTED"}},
)
def cancel(siteId: str, bookingId: str):
    """Cancel a visitor's booking, even after their own deadline. Nobody tells the visitor.

    Repeating it, or cancelling what the visitor cancelled, returns the first result.
    """
    with booking.booking_store() as conn:
        return booking.cancel(conn, siteId, None, bookingId)
