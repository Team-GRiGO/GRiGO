"""Visitor events of published pages, and the daily numbers of people made from them."""

import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import StringConstraints, model_validator

from packages.hidden import gone
from packages.local import db, get, put
from packages.sitespec import B, ID, Strict

KST = timezone(timedelta(hours=9))
# shortcut: anyone can post events, so one site stores at most this many a day.
# Limit each sender instead when real traffic comes near it.
DAILY_EVENTS = 50_000
# Names of the section types that have no title of their own.
NAMES = {
    "SlideHero": "첫 화면",
    "LogoMarquee": "로고",
    "PhotoStrip": "사진",
    "QuickLinks": "바로 가기",
    "LinkCards": "바로 가기",
    "SiteFooter": "맨 아래 정보",
    "SiteFooterColumns": "맨 아래 정보",
}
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


def has_button(block):
    """Whether pressing something in it counts as a click. collect.ts sends the same ones."""

    hidden = set(block.get("hidden") or [])

    def applies(value, path):
        # A plain button goes away with its label. A card keeps its link.
        if gone(hidden, path) or (
            isinstance(value, dict)
            and not value.keys() - {"action", "icon", "kind", "label", "target"}
            and gone(hidden, [*path, "label"])
        ):
            return False
        if isinstance(value, dict):
            return any(
                v == "open-apply" if k in ("action", "target") else applies(v, [*path, k])
                for k, v in value.items()
            )
        return isinstance(value, list) and any(applies(v, [*path, str(i)]) for i, v in enumerate(value))

    return applies(block["props"], []) if "props" in block else block["type"] == "button"


def name_of(block):
    """What the founder calls this part of the page."""
    if "props" not in block:
        return block["text"]
    props = block["props"]
    title = props.get("title")
    for key in ("heading", "lead"):
        if not title and isinstance(props.get(key), dict):
            title = props[key].get("title")
    if isinstance(title, dict):  # a title of two lines
        title = " ".join(title[k] for k in ("line1", "line2") if title.get(k))
    if not title:  # a title in pieces, some of them only an icon
        words = "".join(s.get("text", "") for s in props.get("segments", []))
        title = " ".join(words.split())
    return title or NAMES.get(block["type"], "내용")


def record(conn, site, event):
    page = live_page(conn, site)
    if not page:
        raise HTTPException(404, "no public page")
    if not collecting(conn, site):
        raise HTTPException(403, "collection is off")
    if event.releaseId != page["releaseId"]:
        raise HTTPException(409, "page changed")
    blocks = {b["id"]: b for b in page["spec"]["blocks"]}
    if event.blockId and event.blockId not in blocks:
        raise HTTPException(422, "unknown block")
    if event.type == "click" and not has_button(blocks[event.blockId]):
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
    buttons = {b["id"] for b in blocks if has_button(b)}
    seen = {b["id"]: set() for b in blocks}
    for block, visitor, _ in rows:
        if block:  # a visit has none
            seen[block].add(visitor)
    # The menu of a section page lies on its first screen, so it is not a part to reach.
    parts = [b for b in blocks if not b["type"].startswith("SiteHeader")]
    result = {"reach": [{"name": name_of(b), "seen": len(seen[b["id"]])} for b in parts]}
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
    spec = page["spec"]
    name = spec.get("siteName") or next(
        (b["text"] for b in spec["blocks"] if b["type"] == "heading"), None
    )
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
