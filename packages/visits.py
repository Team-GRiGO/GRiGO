"""Visitor events of published pages, and the daily numbers of people made from them."""

import os
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, StringConstraints, model_validator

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
    consent: bool = Field(strict=True)
    visitId: Token | None = None
    sequence: int = Field(default=0, ge=0, le=100000)
    device: Literal["mobile", "desktop", "unknown"] = "unknown"
    source: Literal["direct", "external", "internal", "unknown", "google", "naver", "instagram", "kakao", "youtube", "facebook"] = "unknown"
    audience: Literal["new", "returning", "unknown"] = "unknown"
    eventId: Token
    visitorId: Token
    releaseId: str
    type: Literal["visit", "seen", "click", "active", "outbound"]
    blockId: ID | None = None

    @model_validator(mode="after")
    def validate_block(self):
        if not self.consent:
            raise ValueError("analytics consent required")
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
        conn.execute("""CREATE TABLE IF NOT EXISTS visit_paths (
            site TEXT, event_id TEXT, visit_id TEXT, seq INTEGER, device TEXT, source TEXT,
            PRIMARY KEY(site,event_id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS visit_audience (
            site TEXT, event_id TEXT, audience TEXT, PRIMARY KEY(site,event_id))""")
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

    def applies(value):
        if isinstance(value, dict):
            return any(
                v == "open-apply" if k in ("action", "target") else applies(v)
                for k, v in value.items()
            )
        return isinstance(value, list) and any(map(applies, value))

    return applies(block["props"]) if "props" in block else block["type"] == "button"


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
    if event.type == "outbound" and not external(blocks[event.blockId]):
        raise HTTPException(422, "no external link")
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


    if event.visitId and event.type=="visit" and event.audience!="unknown":
        conn.execute("INSERT INTO visit_audience VALUES (?,?,?)",(site,event.eventId,event.audience))
    if event.visitId:
        conn.execute("INSERT INTO visit_paths VALUES (?,?,?,?,?,?)",
                     (site,event.eventId,event.visitId,event.sequence,event.device,event.source))


def external(value):
    if isinstance(value, list):
        return any(map(external, value))
    if isinstance(value, dict):
        return any(
            (
                key in ("url", "href", "target", "action")
                and isinstance(item, str)
                and item.startswith(("https://", "http://"))
            )
            or external(item)
            for key, item in value.items()
        )
    return False


def paths_for(conn, site, day, release, start=None, audience=None):
    rows = conn.execute(
        """
        SELECT visitor_id, visit_id, type, block_id, seq, device, source, day, a.audience
        FROM visits v JOIN visit_paths p ON p.site=v.site AND p.event_id=v.event_id
        LEFT JOIN visit_audience a ON a.site=v.site AND a.event_id=v.event_id
        WHERE v.site=? AND day BETWEEN ? AND ? AND release_id=? ORDER BY seq
    """,
        (site, start or day, day, release),
    ).fetchall()
    paths = {}
    groups = {}
    for visitor, visit, kind, block, seq, device, source, date, category in rows:
        paths.setdefault((date, visitor, visit), {}).setdefault((kind, block), seq)
        if kind == "visit" and (date, visitor, visit) not in groups:
            groups[date, visitor, visit] = (device, source)
            if audience is not None:
                audience[category or "unknown"]+=1
    return paths, groups


def at_limit(conn, site, start, end):
    # The daily quota spans every release, including ones replaced during the day.
    return conn.execute(
        "SELECT day FROM visits WHERE site=? AND day BETWEEN ? AND ? "
        "GROUP BY day HAVING COUNT(*) >= ? LIMIT 1",
        (site, start, end, DAILY_EVENTS),
    ).fetchone() is not None


def comparison(conn, site, day, page, paths, groups):
    baseline = get(conn, site, "reach-baseline", page["releaseId"])
    if not baseline:
        return None
    previous = (datetime.fromisoformat(day).date() - timedelta(days=7)).isoformat()
    if at_limit(conn, site, previous, previous):
        return None
    before, prior = paths_for(conn, site, previous, baseline["release"])
    key = ("seen", baseline["block"])
    matched = []
    for group in sorted(set(prior.values()) & set(groups.values())):
        if "unknown" in group:
            continue
        old = [before[k] for k in prior if prior[k] == group]
        new = [paths[k] for k in groups if groups[k] == group]
        if min(len(old), len(new)) >= 30:
            matched.append(
                dict(
                    device=group[0],
                    source=group[1],
                    before=len(old),
                    after=len(new),
                    seenBefore=sum(key in p for p in old),
                    seenAfter=sum(key in p for p in new),
                )
            )
    # A past release cannot gain observations after its comparison window.
    if not matched:
        return None
    return dict(day=previous, groups=matched, block=baseline["block"])


def move_target(spec):
    if spec["schemaVersion"]==1:
        return 1
    return sum(b["type"].startswith(("SiteHeader","Hero","SlideHero")) for b in spec["blocks"])


def daily_paths(conn, site, day, page, days, audience):
    # Period requests release the transaction between days and before analysis.
    end = datetime.fromisoformat(day).date()
    for offset in reversed(range(days)):
        date = (end - timedelta(days=offset)).isoformat()
        with nullcontext(conn) if conn is not None else db(read_only=True) as reader:
            paths, groups = paths_for(reader, site, date, page["releaseId"], audience=audience)
            limited = at_limit(reader, site, date, date)
        yield paths, groups, limited


def journey(conn, site, day, page, days=1, *, eligible=False):
    audience, sources, devices, routes = Counter(), Counter(), Counter(), Counter()
    impressions, clicks, active_counts, missing_counts = Counter(), Counter(), Counter(), Counter()
    start = (datetime.fromisoformat(day).date() - timedelta(days=days - 1)).isoformat()
    total = engaged = exposed = clicked_visits = 0
    limited = False
    blocks = page["spec"]["blocks"]
    actionable = {b["id"] for b in blocks if has_button(b) or external(b)}
    for paths, groups, capped in daily_paths(conn, site, day, page, days, audience):
        limited |= capped
        # Only visit events create groups. Ignore orphan events without silencing other visits.
        total += len(groups)
        for key, (device, source) in groups.items():
            devices[device] += 1
            sources[source] += 1
            path = paths[key]
            route = tuple(event for event in path if event[0] in ("seen", "click", "outbound"))
            if route:
                routes[route] += 1
            did_click = did_see = did_stay = False
            for (kind, block), seq in path.items():
                if kind == "seen":
                    impressions[block] += 1
                    did_see |= block in actionable
                elif kind == "active":
                    did_stay = True
                    active_counts[block] += ("seen", block) in path
                elif kind in ("click", "outbound"):
                    if seq > path.get(("seen", block), float("inf")):
                        clicks[kind, block] += 1
                        did_click = True
                    else:
                        missing_counts[kind, block] += 1
            engaged += did_stay
            exposed += did_see
            clicked_visits += did_click
    if not total and not page["spec"].get("form"):
        return None
    steps = []
    for block in blocks:
        key = block["id"]
        seen = impressions[key]
        actions = []
        if has_button(block):
            actions.append("click")
        if external(block):
            actions.append("outbound")
        for action in actions or ["read"]:
            clicked = clicks[action, key]
            missing = missing_counts[action, key]
            active = active_counts[key]
            if limited:
                advice = "일부 방문 기록이 빠졌을 수 있어 개선 제안을 쉬어 갈게요."
            elif action == "read":
                advice = "열람 구간은 클릭 수로 평가하지 않아요."
            elif missing:
                advice = "일부 기록이 빠져 아직 개선 방향을 정하기 어려워요."
            elif total < 30:
                advice = "아직 방문이 적어요. 30회 이상 모이면 다시 살펴보세요."
            elif not eligible:
                advice = "개선 제안은 방문 기록이 조금 더 모인 뒤에 보여드릴게요."
            elif total - seen > seen - clicked:
                advice = (
                    "이 부분이 화면에 나타나지 않은 방문이 더 많아요. 중요한 내용을 위쪽에서도 안내해 보세요."
                )
            elif seen > clicked:
                advice = "이 부분에서 클릭하지 않은 방문이 있어요. 누르면 무엇을 할 수 있는지 알려 주세요."
            else:
                advice = "현재 기록에서 뚜렷한 이탈 구간이 없어요."
            steps.append(
                dict(
                    id=key,
                    name=name_of(block),
                    action=action,
                    seen=seen,
                    clicked=clicked,
                    active=active,
                    missing=missing,
                    advice=advice,
                )
            )
    move = None
    if (
        eligible and not limited and days == 1 and page["spec"].get("pageType") == "landing"
        # A section impression does not establish visibility of a nested button.
        and page["spec"]["schemaVersion"] == 1
        and total >= 30
    ):
        # A repeated closing button must stay with its own section.
        first_buttons = {}
        for position, block in enumerate(blocks):
            if block["type"] == "button":
                first_buttons.setdefault(block["targetId"], (position, block["id"]))
        movable = {key for position, key in first_buttons.values() if position > move_target(page["spec"])}
        for step in steps:
            if (
                step["id"] in movable
                and step["action"] == "click"
                and not step["missing"]
                and step["seen"] * 2 < total
                and steps[0]["seen"] > step["seen"]
            ):
                move = step["id"]
                break
    return dict(
        limited=limited,
        sectionBased=page["spec"]["schemaVersion"] != 1,
        audience=dict(audience),
        routes=[{"count":count,"events":[{"type":kind,"id":block} for kind,block in route]}
                for route,count in routes.most_common(5)],
        visits=total,
        start=start, end=day,
        devices=dict(devices), sources=dict(sources),
        engaged=engaged, exposed=exposed, clicked=clicked_visits,
        steps=steps,
        move=move,
        comparison=comparison(conn, site, day, page, paths, groups) if conn is not None and days == 1 and not limited else None,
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


def week_visitors(conn, site, today):
    days = [(today - timedelta(days=ago)).isoformat() for ago in range(6, -1, -1)]
    visitors = dict(
        conn.execute(
            "SELECT day, COUNT(DISTINCT visitor_id) FROM visits "
            "WHERE site=? AND day BETWEEN ? AND ? GROUP BY day",
            (site, days[0], days[-1]),
        ).fetchall()
    )
    return [visitors.get(day, 0) for day in days]


def can_advise(counts):
    # The first day is excluded even if several people reload many times.
    return any(counts[:-1]) and sum(counts) >= 10


def visit_report(conn, site):
    """The last seven days in Korean time, or None when the site is not public."""
    page = live_page(conn, site)
    if not page:
        return None
    today = datetime.now(KST).date()
    day = today.isoformat()
    counts = week_visitors(conn, site, today)
    spec = page["spec"]
    name = spec.get("siteName") or next(
        (b["text"] for b in spec["blocks"] if b["type"] == "heading"), None
    )
    before, known = reaction(conn, site, (today - timedelta(days=1)).isoformat(), page)
    return {
        "synthetic": False,
        "journey": journey(conn, site, day, page, eligible=can_advise(counts)),
        "reportId": f"visits-{site}",
        "asOf": day,
        "timezone": "Asia/Seoul",
        "dailyVisitors": counts,
        "baseRelease": page["releaseId"],
        "siteName": name,
        **reaction(conn, site, day, page)[0],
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
