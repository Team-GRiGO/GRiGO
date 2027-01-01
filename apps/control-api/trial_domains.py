"""Local rehearsal of owner-approved .test registrations. No DNS, payment or publishing."""
import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import Field, StrictBool, field_validator

from packages.local import owner
from packages.login import Founder
from packages.sitespec import ROOT, Strict
from packages.trial_environment import local_only

router = APIRouter(
    prefix="/v1/sites/{siteId}/trial-domains",
    dependencies=[Depends(local_only("GRIGO_TRIAL_DOMAINS"))],
    include_in_schema=False,
)
FIRST_YEAR = 12000  # Synthetic KRW amounts. No registrar or billing credentials.
RENEWAL = 15000
QUOTE_SECONDS = 600


def clock():
    return int(time.time())


def account(founder: Annotated[Founder | None, Depends(owner)]) -> Founder:
    # The mock owner token alone has no named account to approve a registration.
    if not founder or founder.provider not in {"google", "kakao"}:
        raise HTTPException(401, "ACCOUNT_REQUIRED")
    return founder


Owner = Annotated[Founder, Depends(account)]


class Request(Strict):
    domain: str = Field(pattern=r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.test$")
    years: int = Field(strict=True, ge=1, le=3)

    @field_validator("domain", mode="before")
    @classmethod
    def normalize(cls, value):
        return value.lower() if isinstance(value, str) and value.isascii() else value


class Approval(Request):
    amount: int = Field(strict=True)
    renewal: int = Field(strict=True)
    ownerConfirmed: StrictBool
    approved: StrictBool
    loseResponse: StrictBool = False


@contextmanager
def ledger():
    # Keep synthetic requests out of the application store and its migration.
    folder = ROOT / os.getenv("GRIGO_DATA", ".local-data")
    folder.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / "trial-domains.sqlite", timeout=2)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""CREATE TABLE IF NOT EXISTS requests (
            id TEXT PRIMARY KEY, site TEXT NOT NULL, owner TEXT NOT NULL, domain TEXT NOT NULL,
            quote TEXT NOT NULL, status TEXT NOT NULL, started INTEGER, expires INTEGER
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS domains ON requests(domain,status,expires)")
        conn.execute("CREATE TABLE IF NOT EXISTS registrar (id TEXT PRIMARY KEY, receipt TEXT NOT NULL)")
        yield conn


def get_request(conn, site, user, key):
    row = conn.execute("SELECT * FROM requests WHERE id=? AND site=? AND owner=?", (key, site, user)).fetchone()
    if not row:
        raise HTTPException(404, "REQUEST_NOT_FOUND")
    return row


def available(conn, domain, now):
    # A quote reserves nothing. An unresolved receipt keeps its claim until reconciled.
    if conn.execute(
        "SELECT 1 FROM requests WHERE domain=? AND (status IN ('checking','review') OR expires>?)",
        (domain, now),
    ).fetchone():
        raise HTTPException(409, "DOMAIN_TAKEN")


def display(row, now):
    quote = json.loads(row["quote"])
    status = row["status"]
    if status == "quoted" and now >= quote["validUntil"]:
        status = "quoteExpired"
    elif status == "registered" and now >= row["expires"]:
        status = "expired"
    return {**quote, "status": status, "expiresAt": row["expires"]}


def receipt(row):
    return {
        "quote": json.loads(row["quote"]), "owner": row["owner"],
        "started": row["started"], "expires": row["expires"],
    }


def end_of_term(now, years):
    start = datetime.fromtimestamp(now, UTC)
    try:
        end = start.replace(year=start.year + years)
    except ValueError:  # February 29 in a non-leap target year.
        end = start.replace(year=start.year + years, day=28)
    return int(end.timestamp())


@router.get("")
def history(siteId: str, user: Owner):
    with ledger() as conn:
        now = clock()
        rows = conn.execute(
            "SELECT * FROM requests WHERE site=? AND owner=? ORDER BY rowid DESC", (siteId, user.userId)
        )
        return [display(row, now) for row in rows]


@router.post("/quotes", status_code=201)
def quote(siteId: str, user: Owner, body: Request):
    with ledger() as conn:
        now = clock()
        available(conn, body.domain, now)
        key = uuid4().hex
        details = {
            "requestId": key, "siteId": siteId, "domain": body.domain, "years": body.years,
            "provider": user.provider, "currency": "KRW", "validUntil": now + QUOTE_SECONDS,
            "amount": FIRST_YEAR + RENEWAL * (body.years - 1), "renewal": RENEWAL,
        }
        conn.execute(
            "INSERT INTO requests (id,site,owner,domain,quote,status) VALUES (?,?,?,?,?,'quoted')",
            (key, siteId, user.userId, body.domain, json.dumps(details)),
        )
        return display(get_request(conn, siteId, user.userId, key), now)


@router.post("/{requestId}/register")
def register(siteId: str, requestId: str, user: Owner, body: Approval, idempotency_key: str = Header()):
    if not body.approved or not body.ownerConfirmed:
        raise HTTPException(422, "APPROVAL_REQUIRED")
    with ledger() as conn:
        row = get_request(conn, siteId, user.userId, requestId)
        now = clock()
        current = display(row, now)
        if idempotency_key != requestId or any(
            current[k] != getattr(body, k) for k in ("domain", "years", "amount", "renewal")
        ):
            raise HTTPException(409, "QUOTE_CHANGED")
        if current["status"] == "quoteExpired":
            raise HTTPException(409, "QUOTE_EXPIRED")
        if current["status"] != "quoted":
            return current
        available(conn, body.domain, now)
        conn.execute(
            "UPDATE requests SET status=?,started=?,expires=? WHERE id=?",
            ("checking" if body.loseResponse else "registered", now, end_of_term(now, body.years), requestId),
        )
        saved = get_request(conn, siteId, user.userId, requestId)
        conn.execute("INSERT INTO registrar VALUES (?,?)", (requestId, json.dumps(receipt(saved))))
    # The simulated registrar accepted the order before the reply went missing.
    if body.loseResponse:
        raise HTTPException(504, "RECEIPT_UNKNOWN")
    return display(saved, now)


@router.post("/{requestId}/check")
def check(siteId: str, requestId: str, user: Owner):
    """Reconcile by the original request ID. This path can never submit an order."""
    with ledger() as conn:
        row = get_request(conn, siteId, user.userId, requestId)
        if row["status"] in {"checking", "review"}:
            found = conn.execute("SELECT receipt FROM registrar WHERE id=?", (requestId,)).fetchone()
            try:
                matches = found and json.loads(found["receipt"]) == receipt(row)
            except json.JSONDecodeError:
                matches = False
            status = "registered" if matches else "review"
            conn.execute("UPDATE requests SET status=? WHERE id=?", (status, requestId))
        return display(get_request(conn, siteId, user.userId, requestId), clock())
