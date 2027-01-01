"""D1 rehearsal. Only local .test routes and synthetic provisioner receipts."""

import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from typing import Literal
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import Field, StrictBool, field_validator
from trial_domains import Owner

from packages.domains import LABEL, RESERVED
from packages.sitespec import ROOT, Strict
from packages.trial_environment import local_only

router = APIRouter(
    prefix="/v1/sites/{siteId}/trial-hosting",
    dependencies=[Depends(local_only("GRIGO_TRIAL_HOSTING"))],
    include_in_schema=False,
)
DAY = 86400
GRACE = 7 * DAY  # Time from unpublishing only. No subscription or billing clock.
START = int(datetime(2030, 1, 1, tzinfo=UTC).timestamp())
MONTHLY = 12000  # Fixed fictional KRW amount, never an invoice or a provider price.
Feature = Literal["forms", "booking"]


class Revision(Strict):
    version: int = Field(strict=True, ge=0)


class Advance(Revision):
    days: int = Field(strict=True, ge=1, le=31)


class Selection(Strict):
    slug: str
    feature: Feature

    @field_validator("slug")
    @classmethod
    def normalize(cls, value):
        slug = value.lower()
        if not value.isascii() or not re.fullmatch(LABEL, slug) or slug.startswith("xn--") or slug in RESERVED:
            raise HTTPException(422, "INVALID_HOST")
        return slug


class Estimate(Selection, Revision):
    pass


class Approval(Selection):
    approved: StrictBool
    ownerConfirmed: StrictBool
    monthlyCost: int = Field(strict=True)


class Quote(Selection):
    requestId: str
    host: str
    monthlyCost: int = MONTHLY
    currency: Literal["KRW"] = "KRW"
    validUntil: int


class Status(Strict):
    mode: Literal["trial"] = "trial"
    state: Literal["shared", "active", "paused", "reclaimed"] = "shared"
    version: int = 0
    now: int = START
    host: str | None = None
    feature: Feature | None = None
    monthlyCost: int = 0
    currency: Literal["KRW"] = "KRW"
    serverId: str | None = None
    dbAccess: bool = False
    dbRole: str | None = None
    dataId: str
    provisionCount: int = 0
    reclaimAt: int | None = None
    quote: Quote | None = None


@contextmanager
def ledger():
    folder = ROOT / os.getenv("GRIGO_DATA", ".local-data")
    folder.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / "trial-hosting.sqlite")) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""CREATE TABLE IF NOT EXISTS plans (
            site TEXT PRIMARY KEY, owner TEXT NOT NULL, host TEXT UNIQUE, payload TEXT NOT NULL
        )""")
        # The fake worker owns its receipts. No DNS, database credentials or processes.
        conn.execute("""CREATE TABLE IF NOT EXISTS allocations (
            request TEXT PRIMARY KEY, site TEXT NOT NULL, owner TEXT NOT NULL,
            server TEXT UNIQUE NOT NULL, role TEXT NOT NULL, approval TEXT NOT NULL, stopped INTEGER
        )""")
        conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_running_server
            ON allocations(site) WHERE stopped IS NULL""")
        conn.execute("""CREATE TABLE IF NOT EXISTS samples (
            id TEXT PRIMARY KEY, site TEXT UNIQUE NOT NULL, example TEXT NOT NULL
        )""")
        yield conn


def current(conn, site, owner, version=None):
    row = conn.execute("SELECT owner,payload FROM plans WHERE site=?", (site,)).fetchone()
    if row is None:
        status = Status(dataId="sample_" + uuid5(NAMESPACE_URL, "https://hosting.test/" + site).hex)
    elif row["owner"] != owner:
        raise HTTPException(403, "WRONG_OWNER")
    else:
        status = Status.model_validate_json(row["payload"])
    if version is not None and version != status.version:
        raise HTTPException(409, "STATE_CHANGED")
    return status


def save(conn, site, owner, status):
    status.version += 1
    conn.execute(
        """INSERT INTO plans(site,owner,host,payload) VALUES(?,?,?,?)
           ON CONFLICT(site) DO UPDATE SET host=excluded.host,payload=excluded.payload""",
        (site, owner, status.host, status.model_dump_json()),
    )
    return status


def available(conn, site, host):
    if conn.execute("SELECT 1 FROM plans WHERE host=? AND site<>?", (host, site)).fetchone():
        raise HTTPException(409, "HOST_TAKEN")


def estimate(slug, feature, now):
    return Quote(requestId=uuid4().hex, slug=slug, host=slug + ".hosting.test",
                 feature=feature, validUntil=now + 600)


@router.get("")
def read(siteId: str, user: Owner) -> Status:
    with ledger() as conn:
        return current(conn, siteId, user.userId)


@router.post("/quotes")
def quote(siteId: str, body: Estimate, user: Owner) -> Status:
    with ledger() as conn:
        status = current(conn, siteId, user.userId, body.version)
        if status.state != "shared":
            raise HTTPException(409, "STATE_CONFLICT")
        status.quote = estimate(body.slug, body.feature, status.now)
        available(conn, siteId, status.quote.host)
        return save(conn, siteId, user.userId, status)


def provision(conn, site, owner, status, quote, approval):
    """Fake #124/#60 provisioner. Restart with a new server and the same site data."""
    status.serverId = "server_" + uuid4().hex
    status.dbRole = status.dbRole or "role_" + uuid4().hex
    conn.execute(
        "INSERT INTO allocations(request,site,owner,server,role,approval) VALUES(?,?,?,?,?,?)",
        (quote.requestId, site, owner, status.serverId, status.dbRole, approval.model_dump_json()),
    )
    conn.execute("INSERT INTO samples VALUES(?,?,?) ON CONFLICT(id) DO NOTHING",
                 (status.dataId, site, "synthetic sample"))
    status.dbAccess = True
    status.provisionCount += 1


@router.post("/{requestId}/approve")
def approve(siteId: str, requestId: str, body: Approval, user: Owner, idempotency_key: str = Header()) -> Status:
    if not body.approved or not body.ownerConfirmed:
        raise HTTPException(422, "APPROVAL_REQUIRED")
    if idempotency_key != requestId:
        raise HTTPException(409, "QUOTE_CHANGED")
    with ledger() as conn:
        status = current(conn, siteId, user.userId)
        prior = conn.execute(
            "SELECT approval FROM allocations WHERE request=? AND site=? AND owner=?",
            (requestId, siteId, user.userId),
        ).fetchone()
        if prior:
            if Approval.model_validate_json(prior["approval"]) != body:
                raise HTTPException(409, "QUOTE_CHANGED")
            # A delayed retry must never reopen or recreate a retired server.
            return status
        offer = status.quote
        if not offer or requestId != offer.requestId or any(
            getattr(body, name) != getattr(offer, name) for name in ("slug", "feature", "monthlyCost")
        ):
            raise HTTPException(409, "QUOTE_CHANGED")
        if status.now >= offer.validUntil:
            raise HTTPException(409, "QUOTE_EXPIRED")
        # A quote reserves nothing. The host and one allocation commit together.
        available(conn, siteId, offer.host)
        provision(conn, siteId, user.userId, status, offer, body)
        status.host, status.feature, status.monthlyCost = offer.host, offer.feature, offer.monthlyCost
        status.state, status.quote = "active", None
        return save(conn, siteId, user.userId, status)


@router.post("/unpublish")
def unpublish(siteId: str, body: Revision, user: Owner) -> Status:
    with ledger() as conn:
        status = current(conn, siteId, user.userId, body.version)
        if status.state != "active":
            raise HTTPException(409, "STATE_CONFLICT")
        status.state, status.reclaimAt = "paused", status.now + GRACE
        return save(conn, siteId, user.userId, status)


@router.post("/advance")
def advance(siteId: str, body: Advance, user: Owner) -> Status:
    with ledger() as conn:
        status = current(conn, siteId, user.userId, body.version)
        status.now += body.days * DAY
        if status.state == "paused" and status.now >= status.reclaimAt:
            conn.execute(
                "UPDATE allocations SET stopped=? WHERE site=? AND server=? AND stopped IS NULL",
                (status.reclaimAt, siteId, status.serverId),
            )
            status.state, status.serverId, status.reclaimAt = "reclaimed", None, None
            status.dbAccess, status.monthlyCost = False, 0
        return save(conn, siteId, user.userId, status)


@router.post("/resume")
def resume(siteId: str, body: Revision, user: Owner) -> Status:
    with ledger() as conn:
        status = current(conn, siteId, user.userId, body.version)
        if status.state == "paused":
            status.state, status.reclaimAt = "active", None
        elif status.state == "reclaimed":
            # New resources require fresh confirmation even at the same price.
            if status.quote and status.now < status.quote.validUntil:
                return status
            status.quote = estimate(status.host.split(".")[0], status.feature, status.now)
        else:
            raise HTTPException(409, "STATE_CONFLICT")
        return save(conn, siteId, user.userId, status)


@router.get("/route")
def route(siteId: str, host: str, user: Owner):
    """Owner-only probe. It never follows a URL or opens a public path."""
    with ledger() as conn:
        status = current(conn, siteId, user.userId)
        if status.state != "active" or not host.isascii() or host.lower() != status.host:
            raise HTTPException(404, "ROUTE_NOT_FOUND")
        return {"host": status.host, "serverId": status.serverId, "feature": status.feature}
