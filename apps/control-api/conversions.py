from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from usage import KST, Day

from packages import conversions
from packages.admin_login import operator
from packages.login import STATE_TTL
from packages.sitespec import Strict

router = APIRouter(prefix="/v1/admin/conversions", dependencies=[Depends(operator)])
DEADLINE = timedelta(hours=168)
Status = Literal["none", "observing", "final"]


class Login(Strict):
    started: int
    succeeded: int
    pending: int
    rate: float | None
    status: Status


class FirstGenerationAccepted(Strict):
    accounts: int
    accepted: int
    observing: int
    expired: int
    unknown: int
    rate: float | None
    status: Status


class Conversions(Strict):
    asOf: datetime
    recording: bool
    since: datetime | None
    start: datetime
    end: datetime
    login: Login
    firstGenerationAccepted: FirstGenerationAccepted


def rate(part, whole, waiting):
    return {
        "rate": part / whole if whole else None,
        "status": "none" if not whole else "observing" if waiting else "final",
    }


def first_generation_accepted(rows, at, unfinished):
    counts = dict.fromkeys(("accepted", "observing", "expired", "unknown"), 0)
    for login, known, generated in rows:
        if not known:
            counts["unknown"] += 1
        elif generated and generated - login <= DEADLINE:
            counts["accepted"] += 1
        else:
            counts["observing" if at - login <= DEADLINE else "expired"] += 1
    accounts = len(rows) - counts["unknown"]
    return {"accounts": accounts, **counts, **rate(counts["accepted"], accounts, counts["observing"] or unfinished)}


@router.get("", response_model=Conversions)
def summary(period: Literal["today", "month", "custom"] = "today",
            start: Day = None, end: Day = None):
    at = conversions.now()
    today = at.astimezone(KST).date()
    # Same rules as the usage API.
    try:
        if period == "custom":
            if start is None or end is None:
                raise ValueError
            first, last = date.fromisoformat(start), date.fromisoformat(end)
            if first < date(2000, 1, 1) or not 1 <= (last - first).days <= 31:
                raise ValueError
        else:
            if start is not None or end is not None:
                raise ValueError
            first = today if period == "today" else today.replace(day=1)
            last = today + timedelta(days=1) if period == "today" else (
                (first + timedelta(days=32)).replace(day=1)
            )
    except (ValueError, OverflowError):
        raise HTTPException(422, "Invalid conversion period") from None
    start_at = datetime(first.year, first.month, first.day, tzinfo=KST)
    end_at = datetime(last.year, last.month, last.day, tzinfo=KST)
    counting, (started, succeeded, pending), rows = conversions.period(
        start_at, end_at, at, timedelta(seconds=STATE_TTL)
    )
    unfinished = at < end_at  # more can still come
    return {
        "asOf": at, "recording": conversions.enabled(), "since": counting,
        "start": start_at, "end": end_at,
        "login": {"started": started, "succeeded": succeeded, "pending": pending,
                  **rate(succeeded, started, pending or unfinished)},
        "firstGenerationAccepted": first_generation_accepted(rows, at, unfinished),
    }
