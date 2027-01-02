from datetime import date, datetime, timedelta
from threading import Lock
from typing import Literal

from fastapi import APIRouter, Depends
from usage import KST, Day, period_range

from packages import traffic
from packages.admin_login import operator
from packages.local import db
from packages.sitespec import Strict

router = APIRouter(prefix="/v1/admin/traffic", dependencies=[Depends(operator)])
FIVE_MINUTES, HOUR = 300, 3600
SETTLED = timedelta(minutes=3)  # the server sends once a minute and CloudWatch needs up to two more
# CloudWatch keeps five-minute sums for 63 days and hourly ones for 455. One day is left for safety.
FINE, KEPT = timedelta(days=62), timedelta(days=454)
FRESH, RETRY = timedelta(minutes=2), timedelta(seconds=30)
CACHE = {}  # period: (when to ask again, last answer)
CACHED = 32
LOCK = Lock()  # one query at a time, so waiting requests use the answer of the first


class Covered(Strict):
    start: datetime
    end: datetime


class DayViews(Strict):
    date: date
    landing: int | None
    missingMinutes: int


class Requests(Strict):
    service: Literal["control", "public", "login", "admin"]
    requests: int | None


class Traffic(Strict):
    asOf: datetime
    start: datetime
    end: datetime
    status: Literal["off", "waiting", "ok", "delayed", "failed", "stale", "unavailable"]
    since: datetime | None
    updatedAt: datetime | None
    collectedAt: datetime | None
    covered: Covered | None
    missingMinutes: int
    landing: int | None
    days: list[DayViews]
    services: list[Requests]


def floor(at, step=FIVE_MINUTES):
    return int(at.timestamp()) // step * step


def moment(epoch):
    return datetime.fromtimestamp(epoch, KST)


def report(start, end, since, at):
    """What changes once CloudWatch has answered. Empty when nothing can be there yet."""
    step = HOUR if start < at - FINE else FIVE_MINUTES
    begun = floor(since, step)
    first = max(floor(start), begun, floor(at - KEPT, step))
    last = min(floor(end), floor(at - SETTLED))
    if first >= last:
        return {}
    running = last < floor(end)
    # Look past midnight, so an outage that began yesterday is not a new delay today.
    look = max(first - 2 * step, begun) if running else first
    found = traffic.read(look, last, step)
    alive = [t for t in range(look, last, step) if found["heartbeat"].get(t)]
    collected = alive[-1] + step if alive else None
    behind = (last - (collected or look)) // step if running else 0
    # The latest gap can still be filled in, so the status reports it and not the missing time.
    until = max(first, collected or first) if running else last
    inside = [t for t in alive if t >= first]

    def missing(times):
        # One heartbeat a minute from each process, so fewer than the minutes means that some were lost.
        return sum(max(0, (t + step - max(t, floor(since, 60))) // 60 - found["heartbeat"].get(t, 0)) for t in times)

    def total(name, times):
        return sum(found[name].get(t, 0) for t in times) if times else None

    days = {}
    for t in range(first, until, step):
        days.setdefault(moment(t).date(), []).append(t)
    kept = set(inside)
    return {
        "status": "ok" if not behind else "delayed" if behind == 1 else "failed",
        "updatedAt": at,
        "collectedAt": moment(collected) if collected else None,
        "covered": {"start": moment(first), "end": moment(until)} if until > first else None,
        "missingMinutes": missing(range(first, until, step)),
        "landing": total("landing", inside),
        "days": [
            {"date": day, "landing": total("landing", [t for t in times if t in kept]),
             "missingMinutes": missing(times)}
            for day, times in days.items()
        ],
        "services": [{"service": name, "requests": total(name, inside)} for name in traffic.SERVICES],
    }


@router.get("", response_model=Traffic)
def summary(period: Literal["today", "month", "custom"] = "today",
            start: Day = None, end: Day = None):
    at = traffic.now()
    start_at, end_at = period_range(period, start, end, at)
    empty = {
        "asOf": at, "start": start_at, "end": end_at, "status": "waiting", "since": None, "updatedAt": None,
        "collectedAt": None, "covered": None, "missingMinutes": 0, "landing": None, "days": [],
        "services": [{"service": name, "requests": None} for name in traffic.SERVICES],
    }
    if not traffic.enabled():
        return empty | {"status": "off"}
    with db(read_only=True) as conn:
        since = traffic.since(conn)
    if since is None:
        return empty
    empty["since"] = since
    with LOCK:
        again, last = CACHE.pop((start_at, end_at), (at, empty))
        if at >= again:
            try:
                answer = report(start_at, end_at, since, at)
                # A missed interval shows as soon as it should have arrived.
                settles = moment(floor(at - SETTLED) + FIVE_MINUTES) + SETTLED
                last, again = empty | answer, min(at + FRESH, settles) if answer else at
            except Exception as error:  # noqa: BLE001 - AWS errors can name the account
                traffic.warn("traffic query failed", error)
                last = last | {"asOf": at, "status": "stale" if last["updatedAt"] else "unavailable"}
                again = at + RETRY
        CACHE[start_at, end_at] = again, last
        while len(CACHE) > CACHED:
            del CACHE[next(iter(CACHE))]
        return last
