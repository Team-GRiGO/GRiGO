import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from threading import Event, Thread
from typing import Literal

from fastapi import APIRouter, Depends
from usage import KST, Day, dates

from packages import aws_costs
from packages.admin_login import operator
from packages.sitespec import Strict


@asynccontextmanager
async def lifespan(_):
    if not aws_costs.enabled():
        yield
        return
    stopped = Event()
    worker = Thread(target=aws_costs.collect_loop, args=(stopped,), name="aws-costs", daemon=True)
    worker.start()
    try:
        yield
    finally:
        stopped.set()
        # Do not hold a restart for a slow AWS reply. The claim expires and is tried again.
        await asyncio.to_thread(worker.join, 5)


router = APIRouter(prefix="/v1/admin/aws-costs", dependencies=[Depends(operator)], lifespan=lifespan)


class Service(Strict):
    service: str
    usd: float


class AwsTotals(Strict):
    direct: float
    services: list[Service]
    shared: float
    untagged: float
    estimated: bool


class Covered(Strict):
    first: date
    last: date
    days: int


class Queried(Strict):
    start: date
    end: date


class AwsCosts(Strict):
    asOf: datetime
    enabled: bool
    failed: bool
    lastSuccess: datetime | None
    queried: Queried | None
    start: date
    end: date
    covered: Covered | None
    pendingDays: int
    uncollectedDays: int
    totals: AwsTotals | None


def total(days):
    services = {}
    for day in days:
        for service, amount in day["direct"].items():
            services[service] = services.get(service, Decimal(0)) + Decimal(amount)
    return {
        "direct": sum(services.values()),
        "services": [{"service": service, "usd": amount}
                     for service, amount in sorted(services.items(), key=lambda item: (-item[1], item[0]))],
        "shared": sum(Decimal(day["shared"]) for day in days),
        "untagged": sum(Decimal(day["untagged"]) for day in days),
        "estimated": any(day["estimated"] for day in days),
    }


@router.get("", response_model=AwsCosts)
def summary(period: Literal["today", "month", "custom"] = "today",
            start: Day = None, end: Day = None):
    at = aws_costs.now()
    first, last = dates(period, start, end, at)
    status, records = aws_costs.period(first, last)
    queried = status and status["queried"]
    days = {day: record for day, record in records.items() if record["reported"]}
    pending = uncollected = 0
    arrived = min(last, at.astimezone(KST).date() + timedelta(days=1))
    for i in range((arrived - first).days):
        day = (first + timedelta(days=i)).isoformat()
        if day in days:
            continue
        # Days after the last query are still to come, unless collection is off.
        if day in records or (aws_costs.enabled() and queried and day >= queried["end"]):
            pending += 1
        else:
            uncollected += 1
    return {
        "asOf": at, "enabled": aws_costs.enabled(), "failed": bool(status and status["failed"]),
        "lastSuccess": status and status["succeededAt"], "queried": queried, "start": first, "end": last,
        "covered": {"first": min(days), "last": max(days), "days": len(days)} if days else None,
        "pendingDays": pending, "uncollectedDays": uncollected,
        "totals": total(days.values()) if days else None,
    }
