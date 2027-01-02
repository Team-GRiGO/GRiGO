"""Visitor events of published pages, and the daily numbers of people made from them."""

import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import StringConstraints, model_validator

from packages.hidden import gone
from packages.local import db, get, put
from packages.sitespec import B, ID, PHOTO_WORDS, Strict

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
        if os.getenv("GRIGO_STORAGE") == "rds":
            yield conn
            return
        conn.execute(
            """CREATE TABLE IF NOT EXISTS visits (
                site TEXT, event_id TEXT, day TEXT, release_id TEXT,
                visitor_id TEXT, type TEXT, block_id TEXT,
                PRIMARY KEY(site, event_id)
            )"""
        )
        # Keep event hours in a separate table so older releases using positional
        # 7-column INSERT INTO visits VALUES (...) keep working during rollback.
        conn.execute(
            """CREATE TABLE IF NOT EXISTS visit_hours (
                site TEXT, event_id TEXT, hour INTEGER,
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


def _texts(value, path):
    if isinstance(value, str):
        return [(path, value)] if value.strip() else []
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    return [found for k, v in items for found in _texts(v, [*path, str(k)])]


def has_button(block):
    """Whether pressing something in it counts as a click. collect.ts sends the same ones.

    apps/studio/app/apply-button.ts follows the same rules. fixtures/apply-buttons.json tests both."""

    hidden = set(block.get("hidden") or [])

    def unlinked(value, path):
        """Whether a card lost its link: its drawn button, or all that shows in it, was taken off."""
        at = ".".join(path) + "@"
        if any(key.startswith(at + "site-button.") for key in hidden):
            return True
        shown = [(p, text.startswith("asset_")) for p, text in _texts(value, path)]
        shown = [(p, photo) for p, photo in shown if p[-1] != "tab" and (photo or p[-1] in PHOTO_WORDS)]
        # A card without a photo has something the page draws, like an arrow. The link stays until that goes too.
        pictured = any(photo for _, photo in shown) or any(key.startswith(at) for key in hidden)
        return pictured and bool(shown) and all(gone(hidden, p) for p, _ in shown)

    def applies(value, path):
        # A plain button goes away with its label. A card keeps its link.
        if gone(hidden, path) or (
            isinstance(value, dict)
            and not value.keys() - {"action", "icon", "kind", "label", "target"}
            and gone(hidden, [*path, "label"])
        ) or (isinstance(value, dict) and value.keys() & {"action", "target"} and unlinked(value, path)):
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
    now = datetime.now(KST)
    day = now.date().isoformat()
    stored = conn.execute(
        "SELECT COUNT(*) FROM visits WHERE site=? AND day=?", (site, day)
    ).fetchone()[0]
    if stored >= DAILY_EVENTS:
        raise HTTPException(429, "Daily event limit reached")
    conn.execute(
        "INSERT INTO visits (site, event_id, day, release_id, visitor_id, type, block_id) "
        "VALUES (?,?,?,?,?,?,?)",
        (
            site,
            event.eventId,
            day,
            event.releaseId,
            event.visitorId,
            event.type,
            event.blockId,
        ),
    )
    conn.execute(
        "INSERT INTO visit_hours (site, event_id, hour) VALUES (?,?,?)",
        (site, event.eventId, now.hour),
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


def visit_detail(conn, site, days=7):
    """Detailed breakdown for 7 or 30 KST days without extra client collection.

    Visitor IDs rotate each KST day, so multi-day totals sum distinct (day, visitor)
    pairs rather than attempting cross-day identity matching.
    """
    page = live_page(conn, site)
    if not page:
        return None
    today = datetime.now(KST).date()
    period = [(today - timedelta(days=ago)).isoformat() for ago in range(days - 1, -1, -1)]
    start, end = period[0], period[-1]

    visitors_by_day = dict(
        conn.execute(
            "SELECT day, COUNT(DISTINCT visitor_id) FROM visits "
            "WHERE site=? AND day>=? AND day<=? GROUP BY day",
            (site, start, end),
        ).fetchall()
    )
    daily = [visitors_by_day.get(day, 0) for day in period]

    cur_id = page["releaseId"]
    blocks = page["spec"]["blocks"]
    button_blocks = [b for b in blocks if has_button(b)]

    # Aggregate in SQL so 30-day queries never materialize raw event rows in Python.
    # visitor_id matches [a-zA-Z0-9-], so day || ':' || visitor_id is collision-free
    # and works identically in SQLite and PostgreSQL.
    block_stats = {
        block_id: (seen_cnt, clicked_cnt)
        for block_id, seen_cnt, clicked_cnt in conn.execute(
            "SELECT block_id, "
            "COUNT(DISTINCT day || ':' || visitor_id), "
            "COUNT(DISTINCT CASE WHEN type = 'click' THEN day || ':' || visitor_id END) "
            "FROM visits "
            "WHERE site=? AND day>=? AND day<=? AND release_id=? AND block_id IS NOT NULL "
            "GROUP BY block_id",
            (site, start, end, cur_id),
        ).fetchall()
    }

    parts = [b for b in blocks if not b["type"].startswith("SiteHeader")]
    reach = [{"name": name_of(b), "seen": block_stats.get(b["id"], (0, 0))[0]} for b in parts]
    buttons = [
        {
            "blockId": b["id"],
            "name": name_of(b),
            "seen": block_stats.get(b["id"], (0, 0))[0],
            "clicked": block_stats.get(b["id"], (0, 0))[1],
        }
        for b in button_blocks
    ]
    if button_blocks:
        placeholders = ",".join("?" for _ in button_blocks)
        btn_ids = [b["id"] for b in button_blocks]
        cta_seen, cta_clicked = conn.execute(
            f"SELECT COUNT(DISTINCT day || ':' || visitor_id), "
            f"COUNT(DISTINCT CASE WHEN type = 'click' THEN day || ':' || visitor_id END) "
            f"FROM visits "
            f"WHERE site=? AND day>=? AND day<=? AND release_id=? "
            f"AND block_id IN ({placeholders})",
            (site, start, end, cur_id, *btn_ids),
        ).fetchone()
        cta = {"seen": cta_seen, "clicked": cta_clicked}
    else:
        cta = None

    by_hour = {h: 0 for h in range(24)}
    for hour, count in conn.execute(
        "SELECT h.hour, COUNT(DISTINCT v.day || ':' || v.visitor_id) "
        "FROM visits v "
        "JOIN visit_hours h ON v.site = h.site AND v.event_id = h.event_id "
        "WHERE v.site=? AND v.day>=? AND v.day<=? AND h.hour IS NOT NULL "
        "GROUP BY h.hour",
        (site, start, end),
    ).fetchall():
        if 0 <= hour <= 23:
            by_hour[hour] = count
    hourly = [{"hour": h, "visitors": by_hour[h]} for h in range(24)]
    hourly_visitor_days = conn.execute(
        "SELECT COUNT(DISTINCT v.day || ':' || v.visitor_id) "
        "FROM visits v "
        "JOIN visit_hours h ON v.site = h.site AND v.event_id = h.event_id "
        "WHERE v.site=? AND v.day>=? AND v.day<=? AND h.hour IS NOT NULL",
        (site, start, end),
    ).fetchone()[0]

    rel_stats = {
        rid: (v_cnt, c_cnt, first_day, last_day)
        for rid, v_cnt, c_cnt, first_day, last_day in conn.execute(
            "SELECT release_id, "
            "COUNT(DISTINCT day || ':' || visitor_id), "
            "COUNT(DISTINCT CASE WHEN type = 'click' THEN day || ':' || visitor_id END), "
            "MIN(day), MAX(day) "
            "FROM visits "
            "WHERE site=? AND day>=? AND day<=? "
            "GROUP BY release_id",
            (site, start, end),
        ).fetchall()
    }

    release_ids = [cur_id] + sorted(
        (rid for rid in rel_stats if rid != cur_id),
        key=lambda rid: (rel_stats[rid][3], rel_stats[rid][0]),
        reverse=True,
    )
    releases = [
        {
            "releaseId": rid,
            "current": rid == cur_id,
            "visitors": rel_stats[rid][0] if rid in rel_stats else 0,
            "clicked": rel_stats[rid][1] if rid in rel_stats else 0,
            "firstDay": rel_stats[rid][2] if rid in rel_stats else None,
            "lastDay": rel_stats[rid][3] if rid in rel_stats else None,
        }
        for rid in release_ids
    ]

    result = {
        "days": days,
        "asOf": end,
        "timezone": "Asia/Seoul",
        "baseRelease": cur_id,
        "totalVisitorDays": sum(daily),
        "hourlyVisitorDays": hourly_visitor_days,
        "dailyVisitors": daily,
        "reach": reach,
        "buttons": buttons,
        "hourly": hourly,
        "releases": releases,
    }
    if cta is not None:
        result["cta"] = cta
    return result
