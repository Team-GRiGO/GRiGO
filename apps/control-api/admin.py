"""API for the GRiGO operations team. No page text, prompts or members."""

import json
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Annotated, Literal

from conversions import router as conversions
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from incidents import router as incidents
from jobs import expired
from pydantic import Field, StringConstraints
from releases import RELEASE_TTL, Publication, active_version, publication_state
from support_requests import router as support_requests
from usage import router as usage

from packages.admin_login import Operator, operator
from packages.admin_login import router as login
from packages import credits
from packages.local import blocked, db, get, once, put
from packages.sitespec import A, B, Strict
from packages.workspaces import personal_sites

SITES = (A["siteId"], B["siteId"])
SiteId = Annotated[str, StringConstraints(pattern=r"^founder-([ab]|[0-9a-f]{32})$")]
Target = Literal["ai", "publish"]


Caller = Annotated[Operator, Depends(operator)]
# Everything on this router needs a login. Login itself is added at the end.
api = APIRouter(prefix="/v1/admin", dependencies=[Depends(operator)])


class Blocks(Strict):
    ai: bool
    publish: bool


class SiteOverview(Strict):
    siteId: str
    publication: Publication
    releaseId: str | None
    # In effect for this site, by its own block or the one for all sites.
    blocked: Blocks
    siteBlocked: Blocks
    # Keyed by status, or by errorCode for failures.
    jobs: dict[str, int]
    releases: dict[str, int]


class BlockedCounts(Strict):
    ai: int
    publish: int


class OverviewPage(Strict):
    offset: int
    limit: int
    total: int
    nextOffset: int | None
    # Individual control switches on all sites, independent of a global stop.
    blockedCounts: BlockedCounts


class Overview(Strict):
    asOf: datetime
    role: Literal["admin", "viewer"]
    # Blocks set for all sites.
    blocked: Blocks
    sites: list[SiteOverview]
    page: OverviewPage | None = None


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


def outcomes(conn, sites=None, *, details=False):
    """Read each selected task once. Finished tasks need no metadata for counts."""
    query = ("SELECT task.site,task.kind,task.id,task.data FROM records task "
             "WHERE task.kind IN ('job','release') AND NOT EXISTS ("
             "SELECT 1 FROM records source WHERE task.kind='job' AND source.site=task.site "
             "AND source.id=task.id AND source.kind='market-template-job')")
    if sites is not None:
        if not sites:
            return
        query += " AND task.site IN (" + ",".join("?" for _ in sites) + ")"
    for site, kind, key, data in conn.execute(query, sites or ()):
        item = json.loads(data)
        outcome = item.get("errorCode") or item["status"]
        snapshot = None
        # Report what the owner's next read would store, without writing it here.
        if kind == "job":
            if outcome == "running" and expired(conn, site, key, item):
                outcome = "GENERATION_TIMEOUT"
        elif details or outcome == "pending":
            snapshot = get(conn, site, "release-input", key)
            if outcome == "pending" and time.time() >= snapshot["deadline"]:
                outcome = "PUBLISH_TIMEOUT"
        yield site, kind, key, outcome, snapshot


def tasks(conn):
    for site, kind, key, outcome, snapshot in outcomes(conn, details=True):
        job_id = None
        if kind == "job":
            meta = get(conn, site, "job-meta", key) or {}
            # Approved button moves have an editable snapshot, but no AI task.
            if not meta and get(conn, site, "reach-baseline", key):
                continue
            created, type_ = meta.get("createdAt"), meta.get("type")
        else:
            created = snapshot.get("createdAt", snapshot["deadline"] - RELEASE_TTL)
            type_ = "publish"
            job_id = snapshot["source"].get("jobId")
        yield Task(
            siteId=site,
            kind=kind,
            id=key,
            createdAt=when(created),
            type=type_,
            outcome=outcome,
            jobId=job_id,
        )


@api.get("/me", response_model=Operator)
def me(caller: Caller):
    return caller


@api.get("/overview", response_model=Overview, response_model_exclude_unset=True)
def overview(
    caller: Caller,
    limit: int | None = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    siteId: SiteId | None = None,
):
    """Omit limit for the legacy list. siteId selects the page containing that site."""
    if limit is None and (offset or siteId):
        raise HTTPException(422, "Provide limit when paging sites")
    with db(read_only=True) as conn:
        all_sites = [*SITES, *personal_sites(conn)]
        known = set(all_sites)
        stopped = {"ai": set(), "publish": set()}
        for site, target, data in conn.execute(
            "SELECT site,id,data FROM records WHERE kind='control' AND id IN ('ai','publish')"
        ):
            if site in known and json.loads(data):
                stopped[target].add(site)
        global_blocks = blocks(conn, None)
        selected = all_sites
        extra = {}
        if limit is not None:
            if siteId:
                if siteId not in known:
                    raise HTTPException(404, "Unknown site")
                offset = all_sites.index(siteId) // limit * limit
            selected = all_sites[offset:offset + limit]
            extra["page"] = OverviewPage(
                offset=offset, limit=limit, total=len(all_sites),
                nextOffset=offset + limit if offset + limit < len(all_sites) else None,
                blockedCounts=BlockedCounts(ai=len(stopped["ai"]), publish=len(stopped["publish"])),
            )
        counts = defaultdict(Counter)
        for site, kind, _, outcome, _ in outcomes(conn, selected if limit is not None else None):
            counts[site, kind][outcome] += 1
        return Overview(
            asOf=datetime.now(UTC),
            role=caller.role,
            blocked=global_blocks,
            **extra,
            sites=[
                SiteOverview(
                    siteId=site,
                    publication=publication_state(conn, site),
                    releaseId=active_version(conn, site),
                    blocked=Blocks(
                        ai=global_blocks.ai or site in stopped["ai"],
                        publish=global_blocks.publish or site in stopped["publish"],
                    ),
                    siteBlocked=Blocks(
                        ai=site in stopped["ai"], publish=site in stopped["publish"],
                    ),
                    jobs=counts[site, "job"],
                    releases=counts[site, "release"],
                )
                for site in selected
            ],
        )


class ModelRates(Strict):
    # KRW per million tokens. Image surcharge is zero for token-only pricing.
    fresh: float = Field(ge=0, le=1e10)
    cached: float = Field(ge=0, le=1e10)
    cache_write: float = Field(ge=0, le=1e10)
    output: float = Field(ge=0, le=1e10)
    image: float = Field(ge=0, le=1e8)


class Estimate(Strict):
    rates: dict[str, ModelRates]
    storage: float | None = Field(default=None, ge=0, le=1e12)
    traffic: float | None = Field(default=None, ge=0, le=1e12)
    server: float | None = Field(default=None, ge=0, le=1e12)


@api.post("/sites/{siteId}/cost-estimate")
def estimate(siteId: SiteId, body: Estimate):
    """Estimate the last 20 settled jobs at supplied KRW rates. Never changes balances."""
    with db() as conn:
        if siteId not in SITES and siteId not in personal_sites(conn):
            raise HTTPException(404)
        history = credits.summary(conn,siteId)["history"]
    monthly = [body.storage,body.traffic,body.server]
    return {"monthlyKrw":sum(monthly) if None not in monthly else None,
            "actions":credits.estimate(history,body.model_dump()["rates"])}


@api.get("/tasks", response_model=list[Task])
def task_list(
    siteId: SiteId | None = None,
    kind: Literal["job", "release"] | None = None,
    outcome: str | None = None,
    limit: int = Query(50, ge=1, le=200),
):
    """AI jobs and releases, newest first."""
    with db(read_only=True) as conn:
        found = [
            t
            for t in tasks(conn)
            if siteId in (None, t.siteId)
            and kind in (None, t.kind)
            and outcome in (None, t.outcome)
        ]
    oldest = datetime.fromtimestamp(0, UTC)
    return sorted(found, key=lambda t: t.createdAt or oldest, reverse=True)[:limit]


@api.post("/controls", response_model=ControlEntry)
def control(
    body: Control, caller: Caller, idempotency_key: str = Header(min_length=1)
):
    """Stop or resume new AI calls or new releases. Open pages stay up."""
    if caller.role != "admin":
        raise HTTPException(403, "Viewers cannot change controls")
    scope = body.siteId or "*"

    def change(entry_id):
        before = bool(get(conn, scope, "control", body.target))
        entry = ControlEntry(
            **body.model_dump(),
            before=before,
            userId=caller.userId,
            at=datetime.now(UTC),
        ).model_dump(mode="json")
        if before != body.blocked:
            put(conn, scope, "control", body.target, body.blocked)
            put(conn, "*", "control-log", entry_id, entry)
        return entry

    with db() as conn:
        request = {**body.model_dump(), "userId": caller.userId}
        return once(conn, "*", "control", idempotency_key, request, change)


@api.get("/controls", response_model=list[ControlEntry])
def control_log(limit: int = Query(50, ge=1, le=200)):
    """Who stopped or resumed what, newest first."""
    with db() as conn:
        rows = conn.execute(
            "SELECT data FROM records WHERE site='*' AND kind='control-log'"
        ).fetchall()
    entries = [ControlEntry.model_validate_json(row[0]) for row in rows]
    return sorted(entries, key=lambda e: e.at, reverse=True)[:limit]


router = APIRouter()
router.include_router(login)
router.include_router(api)
router.include_router(incidents)
router.include_router(support_requests)
router.include_router(usage)
router.include_router(conversions)
