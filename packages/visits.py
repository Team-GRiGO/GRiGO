"""Visitor events of published pages, and the daily numbers of people made from them."""

import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import StringConstraints, model_validator

from packages.local import db, get, put
from packages.sitespec import B, ID, Strict

KST = timezone(timedelta(hours=9))
# shortcut: anyone can post events, so one site stores at most this many a day.
# Limit each sender instead when real traffic comes near it.
DAILY_EVENTS = 50_000
Token = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9-]{1,64}$")]


class Event(Strict):
    eventId: Token
    visitorId: Token
    releaseId: str
    type: Literal["visit", "seen", "click"]
    blockId: ID | None = None

    @model_validator(mode="after")
    def validate_block(self):
        if (self.type == "visit") != (self.blockId is None):
            raise ValueError("blockId is for seen and click only")
        return self


def split():
    """Split test mode has no path between the two databases for events or the switch."""
    return os.getenv("GRIGO_SPLIT_DB_TEST") == "1"


@contextmanager
def visit_store(scope="control"):
    with db(scope) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS visits (
                site TEXT, event_id TEXT, day TEXT, release_id TEXT,
                visitor_id TEXT, type TEXT, block_id TEXT,
                PRIMARY KEY(site, event_id)
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS visits_day ON visits (site, day)")
        yield conn


def live_page(conn, site):
    """The page visitors see now, or None."""
    if get(conn, site, "publication", "reopenUntil") is not None:
        return None
    active = get(conn, site, "active", "current")
    if not active and site == B["siteId"]:
        return {"siteId": site, "releaseId": B["baseRelease"], "spec": B["current"]}
    return active


def collecting(conn, site):
    return get(conn, site, "collect", "current") is not False


def set_collecting(conn, site, on):
    put(conn, site, "collect", "current", on)


def record(conn, site, event):
    page = live_page(conn, site)
    if not page:
        raise HTTPException(404, "no public page")
    if not collecting(conn, site):
        raise HTTPException(403, "collection is off")
    if event.releaseId != page["releaseId"]:
        raise HTTPException(409, "page changed")
    types = {b["id"]: b["type"] for b in page["spec"]["blocks"]}
    if event.blockId and event.blockId not in types:
        raise HTTPException(422, "unknown block")
    if event.type == "click" and types[event.blockId] != "button":
        raise HTTPException(422, "not a button")
    # Sending a stored event again succeeds, even past the daily limit.
    if conn.execute(
        "SELECT 1 FROM visits WHERE site=? AND event_id=?", (site, event.eventId)
    ).fetchone():
        return
    day = datetime.now(KST).date().isoformat()
    stored = conn.execute(
        "SELECT COUNT(*) FROM visits WHERE site=? AND day=?", (site, day)
    ).fetchone()[0]
    if stored >= DAILY_EVENTS:
        raise HTTPException(429, "Daily event limit reached")
    conn.execute(
        "INSERT INTO visits VALUES (?,?,?,?,?,?,?)",
        (site, event.eventId, day, event.releaseId, event.visitorId, event.type, event.blockId),
    )


def reaction(conn, site, day, page):
    """People who reached each block of this release, and its buttons, on one day.

    Other releases are left out: their blocks can differ under the same id.
    Clicking a button counts as seeing it, so clicked is never above seen.
    """
    rows = conn.execute(
        "SELECT block_id, visitor_id, type FROM visits "
        "WHERE site=? AND day=? AND release_id=?",
        (site, day, page["releaseId"]),
    ).fetchall()
    blocks = page["spec"]["blocks"]
    buttons = {b["id"] for b in blocks if b["type"] == "button"}
    seen = {b["id"]: set() for b in blocks}
    for block, visitor, _ in rows:
        if block:  # a visit has none
            seen[block].add(visitor)
    result = {"reach": [{"name": b["text"], "seen": len(seen[b["id"]])} for b in blocks]}
    if buttons:
        result["cta"] = {
            "seen": len(set().union(*(seen[i] for i in buttons))),
            "clicked": len({visitor for _, visitor, kind in rows if kind == "click"}),
        }
    return result, bool(rows)


def visit_report(conn, site):
    """The last seven days in Korean time, or None when the site is not public."""
    page = live_page(conn, site)
    if not page:
        return None
    today = datetime.now(KST).date()
    days = [(today - timedelta(days=ago)).isoformat() for ago in range(6, -1, -1)]
    visitors = dict(
        conn.execute(
            "SELECT day, COUNT(DISTINCT visitor_id) FROM visits "
            "WHERE site=? AND day>=? GROUP BY day",
            (site, days[0]),
        ).fetchall()
    )
    name = next((b["text"] for b in page["spec"]["blocks"] if b["type"] == "heading"), None)
    before, known = reaction(conn, site, days[-2], page)
    return {
        "synthetic": False,
        "reportId": f"visits-{site}",
        "asOf": days[-1],
        "timezone": "Asia/Seoul",
        "dailyVisitors": [visitors.get(day, 0) for day in days],
        "baseRelease": page["releaseId"],
        "siteName": name,
        **reaction(conn, site, days[-1], page)[0],
        # No comparison when this release had no visitor the day before.
        "before": before if known else None,
    }
