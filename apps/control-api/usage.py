import logging
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from packages import costs, usage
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


class Cost(Strict):
    usd: float
    krw: float


class CostTotals(Cost):
    unpriced: int


class Price(Strict):
    model: str
    date: date
    input: float
    cacheRead: float
    cacheWrite: float
    output: float
    longOver: int
    longInput: float
    longOutput: float
    source: str
    url: str


class Rate(Strict):
    date: date
    krw: float
    source: str
    url: str


class Basis(Strict):
    prices: list[Price]
    rates: list[Rate]


class Totals(Strict):
    tokens: Tokens
    cost: CostTotals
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
    basis: Basis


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
    cost: Cost | None


class Calls(Strict):
    since: datetime
    cost: CostTotals
    calls: list[Call]
    basis: Basis



BASIS = {"prices": costs.PRICES, "rates": costs.RATES}


def price(rows, at):
    for row in rows:
        row["status"] = usage.status(row, at)
        row["cost"] = costs.cost(row)


def cost_totals(rows):
    priced = [row["cost"] for row in rows if row["cost"]]
    return {
        "usd": sum(cost["usd"] for cost in priced), "krw": sum(cost["krw"] for cost in priced),
        "unpriced": sum(row["cost"] is None and row["status"] != "running" for row in rows),
    }


def totals(rows):
    counts = {name: sum(row[name] or 0 for row in rows) for name in usage.TOKENS}
    counts["input"] += sum(  # without an input count, the cached tokens are what is known of it
        (row["cacheRead"] or 0) + (row["cacheWrite"] or 0) for row in rows if row["input"] is None
    )
    return {
        "tokens": dict(counts, total=counts["input"] + counts["output"]),
        "cost": cost_totals(rows),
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


def dates(period, start, end, at):
    """First day and excluded last day of the requested period in Korean dates."""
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
    return first, last


def period_range(period, start, end, at):
    """The same period as Korean midnights."""
    return tuple(datetime(day.year, day.month, day.day, tzinfo=KST) for day in dates(period, start, end, at))


@router.get("", response_model=Usage)
def summary(period: Literal["today", "month", "custom"] = "today",
            start: Day = None, end: Day = None):
    at = usage.now()
    start_at, end_at = period_range(period, start, end, at)
    counting, rows = usage.period(start_at, end_at)
    price(rows, at)
    for row in rows:
        row["date"] = datetime.fromisoformat(row["startedAt"]).astimezone(KST).date()
    return {
        "asOf": at, "since": counting, "start": start_at, "end": end_at, "total": totals(rows),
        "kinds": groups(rows, "kind"), "days": groups(rows, "date"), "sites": groups(rows, "siteId"),
        "basis": BASIS,
    }


@router.get("/calls", response_model=Calls)
def calls(taskId: Annotated[str, Query(pattern=r"^[0-9a-f]{32}$")]):
    at = usage.now()
    counting, rows = usage.task(taskId)
    price(rows, at)
    return {"since": counting, "cost": cost_totals(rows), "basis": BASIS, "calls": [
        {**{name: row[name] for name in Call.model_fields},
         "startedAt": datetime.fromisoformat(row["startedAt"])}
        for row in rows
    ]}
