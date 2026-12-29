"""API for the GRiGO operations team. No page text, prompts or members."""

import json
import os
import time
from collections import Counter
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from jobs import overdue
from pydantic import Field
from releases import RELEASE_TTL, Publication, active_version, publication_state

from packages.local import blocked, db, get, once, put
from packages.login import founder_session
from packages.sitespec import A, B, Strict

SITES = (A["siteId"], B["siteId"])
SiteId = Literal["founder-a", "founder-b"]
Target = Literal["ai", "publish"]


class Operator(Strict):
    userId: str
    role: Literal["admin", "viewer"]


def operator(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    founder = founder_session(request)
    if not founder:
        raise HTTPException(401, "Login required")
    # Read on every request so removing an ID also applies to existing sessions.
    for role, name in (
        ("admin", "GRIGO_ADMIN_USER_IDS"),
        ("viewer", "GRIGO_ADMIN_VIEWER_IDS"),
    ):
        if founder.userId in {u.strip() for u in os.getenv(name, "").split(",")}:
            return Operator(userId=founder.userId, role=role)
    raise HTTPException(403, "Operator access denied")


Caller = Annotated[Operator, Depends(operator)]
router = APIRouter(prefix="/v1/admin", dependencies=[Depends(operator)])


class Blocks(Strict):
    ai: bool
    publish: bool


class SiteOverview(Strict):
    siteId: str
    publication: Publication
    releaseId: str | None
    # In effect for this site, by its own block or the one for all sites.
    blocked: Blocks
    # Keyed by status, or by errorCode for failures.
    jobs: dict[str, int]
    releases: dict[str, int]


class Overview(Strict):
    asOf: datetime
    role: Literal["admin", "viewer"]
    # Blocks set for all sites.
    blocked: Blocks
    sites: list[SiteOverview]


class Task(Strict):
    siteId: str
    kind: Literal["job", "release"]
    id: str
    # None for jobs made before this was recorded.
    createdAt: datetime | None
    type: Literal["generate", "edit", "publish"] | None
    outcome: str
    # The job a release came from. None for B's proposal and restores.
    jobId: str | None = None


class Control(Strict):
    target: Target
    blocked: bool
    # None applies to every site.
    siteId: SiteId | None = None
    reason: str = Field(min_length=1, max_length=500)


class ControlEntry(Control):
    before: bool
    userId: str
    at: datetime


def when(seconds):
    return None if seconds is None else datetime.fromtimestamp(seconds, UTC)


def blocks(conn, site):
    return Blocks(**{name: blocked(conn, site, name) for name in ("ai", "publish")})


def tasks(conn):
    # shortcut: reads every job under the write lock, page in SQL when jobs reach thousands.
    rows = conn.execute(
        "SELECT site, kind, id, data FROM records WHERE kind IN ('job', 'release')"
    ).fetchall()
    for site, kind, key, data in rows:
        item = json.loads(data)
        outcome = item.get("errorCode") or item["status"]
        job_id = None
        # Report what the owner's next read would store, without writing it here.
        if kind == "job":
            meta = get(conn, site, "job-meta", key) or {}
            created, type_ = meta.get("createdAt"), meta.get("type")
            if outcome == "running" and overdue(item):
                outcome = "GENERATION_TIMEOUT"
        else:
            snapshot = get(conn, site, "release-input", key)
            created, type_ = snapshot["deadline"] - RELEASE_TTL, "publish"
            job_id = snapshot["source"].get("jobId")
            if outcome == "pending" and time.time() >= snapshot["deadline"]:
                outcome = "PUBLISH_TIMEOUT"
        yield Task(
            siteId=site,
            kind=kind,
            id=key,
            createdAt=when(created),
            type=type_,
            outcome=outcome,
            jobId=job_id,
        )


@router.get("/overview", response_model=Overview)
def overview(caller: Caller):
    with db() as conn:
        counts = Counter((t.siteId, t.kind, t.outcome) for t in tasks(conn))

        def outcomes(site, kind):
            return {o: n for (s, k, o), n in counts.items() if (s, k) == (site, kind)}

        return Overview(
            asOf=datetime.now(UTC),
            role=caller.role,
            blocked=blocks(conn, None),
            sites=[
                SiteOverview(
                    siteId=site,
                    publication=publication_state(conn, site),
                    releaseId=active_version(conn, site),
                    blocked=blocks(conn, site),
                    jobs=outcomes(site, "job"),
                    releases=outcomes(site, "release"),
                )
                for site in SITES
            ],
        )


@router.get("/tasks", response_model=list[Task])
def task_list(
    siteId: SiteId | None = None,
    kind: Literal["job", "release"] | None = None,
    outcome: str | None = None,
    limit: int = Query(50, ge=1, le=200),
):
    """AI jobs and releases, newest first."""
    with db() as conn:
        found = [
            t
            for t in tasks(conn)
            if siteId in (None, t.siteId)
            and kind in (None, t.kind)
            and outcome in (None, t.outcome)
        ]
    oldest = datetime.fromtimestamp(0, UTC)
    return sorted(found, key=lambda t: t.createdAt or oldest, reverse=True)[:limit]


@router.post("/controls", response_model=ControlEntry)
def control(
    body: Control, caller: Caller, idempotency_key: str = Header(min_length=1)
):
    """Stop or resume new AI calls or new releases. Open pages stay up."""
    if caller.role != "admin":
        raise HTTPException(403, "Viewers cannot change controls")
    scope = body.siteId or "*"

    def change(entry_id):
        entry = ControlEntry(
            **body.model_dump(),
            before=get(conn, scope, "control", body.target) or False,
            userId=caller.userId,
            at=datetime.now(UTC),
        ).model_dump(mode="json")
        put(conn, scope, "control", body.target, body.blocked)
        put(conn, "*", "control-log", entry_id, entry)
        return entry

    with db() as conn:
        request = {**body.model_dump(), "userId": caller.userId}
        return once(conn, "*", "control", idempotency_key, request, change)


@router.get("/controls", response_model=list[ControlEntry])
def control_log(limit: int = Query(50, ge=1, le=200)):
    """Who stopped or resumed what, newest first."""
    with db() as conn:
        rows = conn.execute(
            "SELECT data FROM records WHERE site='*' AND kind='control-log'"
        ).fetchall()
    entries = [ControlEntry.model_validate_json(row[0]) for row in rows]
    return sorted(entries, key=lambda e: e.at, reverse=True)[:limit]
