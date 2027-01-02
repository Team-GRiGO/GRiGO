"""Actual AWS cost per UTC day from Cost Explorer. Every request costs money, so it is off by default."""
import json
import logging
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from packages.local import db, get, put

RETRY = timedelta(hours=1)
PAGES = 20  # a reply that never ends must not keep costing money
STATUS = ("*", "aws-cost-status", "current")
DAYS = "SELECT id, data FROM records WHERE site='*' AND kind='aws-cost' AND id>=? AND id<?"


def now():
    return datetime.now(UTC)


def enabled():
    return os.getenv("GRIGO_AWS_COSTS") == "1"


def due(status, at):
    if status is None:
        return True
    tried = datetime.fromisoformat(status["triedAt"])
    if status["succeededAt"] == status["triedAt"]:
        return tried.date() < at.date()  # 09:00 in Korea is midnight UTC
    return at - tried >= RETRY  # failed, still running elsewhere, or killed


def claim():
    """Reserve this attempt for one server. An abandoned claim expires like a failure."""
    at = now()
    with db(read_only=True) as conn:
        if not due(get(conn, *STATUS), at):
            return None
    with db() as conn:
        status = get(conn, *STATUS)
        if not due(status, at):
            return None
        status = status or {"triedAt": None, "succeededAt": None, "queried": None}
        put(conn, *STATUS, status | {
            "triedAt": at.isoformat(),
            "failed": status["succeededAt"] != status["triedAt"],  # also an attempt that was killed
        })
    return at


def fetch(start, end):
    import boto3
    from botocore.config import Config

    client = boto3.client("ce", region_name="us-east-1", config=Config(
        connect_timeout=5, read_timeout=30, retries={"total_max_attempts": 2},
    ))
    request = {
        "TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()},
        "Granularity": "DAILY", "Metrics": ["UnblendedCost"],
        "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}, {"Type": "TAG", "Key": "Project"}],
    }
    results = []
    for _ in range(PAGES):
        page = client.get_cost_and_usage(**request)
        results += page["ResultsByTime"]
        if not page.get("NextPageToken"):
            return results
        request["NextPageToken"] = page["NextPageToken"]
    raise RuntimeError("Too many pages")


def attribute(results, start, end):
    days = {
        (start + timedelta(days=i)).isoformat():
            {"reported": False, "estimated": False, "direct": {}, "shared": Decimal(0), "untagged": Decimal(0)}
        for i in range((end - start).days)
    }
    for result in results:  # one day can continue on the next page
        day = days[result["TimePeriod"]["Start"]]
        day["estimated"] |= result["Estimated"]
        # An estimated day without any cost has not reached Cost Explorer yet. It is not zero.
        day["reported"] |= bool(result["Groups"]) or not result["Estimated"]
        for group in result["Groups"]:
            service, tag = group["Keys"]
            name, _, project = tag.partition("$")
            cost = group["Metrics"]["UnblendedCost"]
            amount = Decimal(cost["Amount"])
            if name != "Project" or cost["Unit"] != "USD" or not amount.is_finite():
                raise ValueError("Unexpected cost")
            if project == "GRiGO":
                day["direct"][service] = day["direct"].get(service, Decimal(0)) + amount
            elif project == "Shared":
                day["shared"] += amount
            elif not project:
                day["untagged"] += amount
    return json.loads(json.dumps(days, default=str))  # amounts as decimal strings


def collect():
    at = claim()
    if at is None:
        return
    end = at.date()  # excluded: today has only begun
    start = (end.replace(day=1) - timedelta(days=1)).replace(day=1)
    days = None
    try:
        days = attribute(fetch(start, end), start, end)
    except Exception as error:  # noqa: BLE001 - AWS messages can name the account
        response = getattr(error, "response", None) or {}  # None on timeouts
        code = response.get("Error", {}).get("Code", type(error).__name__)
        logging.getLogger(__name__).warning("AWS costs not collected: %s", code)
    with db(wait=30) as conn:
        status = get(conn, *STATUS)
        if status["triedAt"] != at.isoformat():  # took so long that another attempt began
            return
        if days is None:
            put(conn, *STATUS, status | {"failed": True})
            return
        for day, costs in days.items():
            # A reply without a day that was there before says nothing about its cost.
            if costs["reported"] or not (get(conn, "*", "aws-cost", day) or {}).get("reported"):
                put(conn, "*", "aws-cost", day, costs)
        put(conn, *STATUS, status | {
            "succeededAt": status["triedAt"], "failed": False,
            "queried": {"start": start.isoformat(), "end": end.isoformat()},
        })


def collect_loop(stopped):
    while True:
        try:
            collect()
        except Exception as error:  # noqa: BLE001 - a busy database must not end the thread
            logging.getLogger(__name__).warning("AWS costs not saved: %s", type(error).__name__)
        if stopped.wait(60):
            return


def period(start: date, end: date):
    with db(read_only=True) as conn:
        status = get(conn, *STATUS)
        rows = conn.execute(DAYS, (start.isoformat(), end.isoformat())).fetchall()
    return status, {day: json.loads(data) for day, data in rows}
