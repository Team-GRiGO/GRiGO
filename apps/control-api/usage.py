import logging
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from packages import usage
from packages.admin_login import operator
from packages.sitespec import Strict

KST = timezone(timedelta(hours=9))
Day = Annotated[str | None, Query(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
Status = Literal["running", "confirmed", "partial", "unknown"]


# A lifespan, not on_startup: FastAPI runs on_startup again for every router around this one.
@asynccontextmanager
async def lifespan(_):
    attempt(usage.start)
    yield
    attempt(usage.stop)


def attempt(save):
    try:
        save()
    except Exception as error:  # noqa: BLE001
        logging.getLogger(__name__).warning("token usage not saved: %s", type(error).__name__)


router = APIRouter(prefix="/v1/admin/usage", dependencies=[Depends(operator)], lifespan=lifespan)


class Tokens(Strict):
    input: int
    cacheRead: int
    cacheWrite: int
    output: int
    total: int


class Totals(Strict):
    tokens: Tokens
    tasks: int
    calls: int
    unconfirmed: int
    running: int


class Kind(Totals):
    kind: str


class DayTotals(Totals):
    date: date


class SiteTotals(Totals):
    siteId: str | None


class Usage(Strict):
    asOf: datetime
    since: datetime
    start: datetime
    end: datetime
    total: Totals
    kinds: list[Kind]
    days: list[DayTotals]
    sites: list[SiteTotals]


class Call(Strict):
    attemptId: str
    order: int
    siteId: str | None
    kind: str
    model: str
    startedAt: datetime
    status: Status
    result: str | None
    input: int | None
    cacheRead: int | None
    cacheWrite: int | None
    output: int | None
    latencyMs: int | None


class Calls(Strict):
    since: datetime
    calls: list[Call]


def totals(rows):
    counts = {name: sum(row[name] or 0 for row in rows) for name in usage.TOKENS}
    counts["input"] += sum(  # without an input count, the cached tokens are what is known of it
        (row["cacheRead"] or 0) + (row["cacheWrite"] or 0) for row in rows if row["input"] is None
    )
    return {
        "tokens": dict(counts, total=counts["input"] + counts["output"]),
        "tasks": len({row["taskId"] for row in rows}),
        "calls": len(rows),
        "unconfirmed": sum(row["status"] in ("partial", "unknown") for row in rows),
        "running": sum(row["status"] == "running" for row in rows),
    }


def groups(rows, field):
    grouped = {}
    for row in rows:
        grouped.setdefault(row[field], []).append(row)
    return [{field: key, **totals(grouped[key])} for key in sorted(grouped, key=lambda key: key or "")]


@router.get("", response_model=Usage)
def summary(period: Literal["today", "month", "custom"] = "today",
            start: Day = None, end: Day = None):
    at = usage.now()
    today = at.astimezone(KST).date()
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
        raise HTTPException(422, "Invalid usage period") from None
    start_at = datetime(first.year, first.month, first.day, tzinfo=KST)
    end_at = datetime(last.year, last.month, last.day, tzinfo=KST)
    counting, rows = usage.period(start_at, end_at)
    for row in rows:
        row["status"] = usage.status(row, at)
        row["date"] = datetime.fromisoformat(row["startedAt"]).astimezone(KST).date()
    return {
        "asOf": at, "since": counting, "start": start_at, "end": end_at, "total": totals(rows),
        "kinds": groups(rows, "kind"), "days": groups(rows, "date"), "sites": groups(rows, "siteId"),
    }


@router.get("/calls", response_model=Calls)
def calls(taskId: Annotated[str, Query(pattern=r"^[0-9a-f]{32}$")]):
    at = usage.now()
    counting, rows = usage.task(taskId)
    return {"since": counting, "calls": [
        {**{name: row[name] for name in Call.model_fields if name != "status"},
         "startedAt": datetime.fromisoformat(row["startedAt"]), "status": usage.status(row, at)}
        for row in rows
    ]}
