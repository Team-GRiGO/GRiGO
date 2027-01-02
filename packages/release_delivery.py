"""Local prototype of durable cross-database delivery; not wired to live APIs.

Callers must authenticate approval and guard access to both databases. A hash
detects accidental mutation; it does not authenticate a publisher.
"""

import hashlib
import json
from typing import Literal

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from pydantic import Field, model_validator

from packages.domains import AdditionalPage, Pages, invalid_slug
from packages.sitespec import ExistingPage, Page, Strict
from packages.split_images import ImageUnavailable
from packages.split_runtime import baseline


class ReleaseEvent(Strict):
    request_id: str = Field(min_length=1, max_length=128)
    site_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z][a-zA-Z0-9_-]*$")
    target: Literal["sandbox", "live"]
    expected_generation: int = Field(strict=True, ge=0)
    generation: int = Field(strict=True, ge=1)
    release_id: str = Field(min_length=1, max_length=128)
    spec: Page | ExistingPage
    images: dict[str, str] | None = Field(default=None, max_length=50)
    # Omission preserves the exact digest of single-page events already queued.
    pages: list[AdditionalPage] | None = None
    slugs: list[str] | None = Field(default=None, max_length=5)

    @model_validator(mode="after")
    def validated_routes(self):
        if self.pages is not None:
            Pages(pages=self.pages)
        if self.slugs and (len(self.slugs) != len(set(self.slugs)) or any(map(invalid_slug, self.slugs))):
            raise ValueError("invalid publication address")
        return self


class Withdrawn(ValueError):
    """An explicit site stop cancelled this request on the target."""


class AddressTaken(ValueError):
    """A permanent conflict. Retrying must never reassign an existing address."""


def pending_outcome(conn, site, request_id) -> Literal["delivered", "pending", "failed"] | None:
    """Observe one pending control request under its writer lock. Never change the outbox."""
    from packages.local import put

    row = conn.execute(
        "SELECT delivered,last_error FROM grigo_delivery.outbox WHERE request_id=?", (request_id,),
    ).fetchone()
    if not row:
        return None
    if row[0]:
        return "delivered"
    code = {
        "AddressTaken": "DOMAIN_TAKEN", "ImageUnavailable": "SITE_IMAGE_UNAVAILABLE", "Withdrawn": "PUBLISH_CANCELLED",
    }.get(row[1])
    if not code:
        return "pending"
    put(conn, site, "release", request_id, {"requestId": request_id, "status": "failed", "errorCode": code})
    return "failed"


def claim_address(conn, site, slug):
    if invalid_slug(slug):
        raise ValueError("invalid publication address")
    conn.execute(
        "INSERT INTO grigo_delivery.addresses(slug,site_id) VALUES (%s,%s) ON CONFLICT (slug) DO NOTHING",
        (slug, site),
    )
    owned = conn.execute("SELECT slug FROM grigo_delivery.addresses WHERE site_id=%s", (site,)).fetchall()
    if (slug,) not in owned or len(owned) > 5:
        raise AddressTaken("unavailable publication address")


def checksum(event: ReleaseEvent) -> str:
    payload = json.dumps(event.model_dump(exclude_none=True), sort_keys=True,
                         separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(payload).hexdigest()


def enqueue(conn: psycopg.Connection, event: ReleaseEvent) -> None:
    """Insert into the caller's control transaction, without committing it."""
    if event.generation != event.expected_generation + 1:
        raise ValueError("invalid generation")
    digest = checksum(event)
    conn.execute(
        "INSERT INTO grigo_delivery.outbox (request_id, payload, digest) VALUES (%s,%s,%s) "
        "ON CONFLICT (request_id) DO NOTHING",
        (event.request_id, Jsonb(event.model_dump(exclude_none=True)), digest),
    )
    row = conn.execute("SELECT digest FROM grigo_delivery.outbox WHERE request_id=%s", (event.request_id,)).fetchone()
    if row is None or row[0] != digest:
        raise ValueError("request id already used for another release")


def apply(conn: psycopg.Connection, event: ReleaseEvent, digest: str, *, target: str) -> None:
    """Apply in one target transaction; repeated identical events are harmless."""
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError("runtime connection must not have an open transaction")
    if target != event.target or checksum(event) != digest:
        raise ValueError("release target or checksum mismatch")
    if event.generation != event.expected_generation + 1:
        raise ValueError("invalid generation")
    with conn.transaction():
        configured = conn.execute("SELECT target FROM grigo_delivery.environment WHERE singleton=true").fetchone()
        if not configured or configured[0] != target:
            raise ValueError("runtime database environment mismatch")
        # Form acceptance and visit collection use this lock too. Readers of
        # the active generation do not need UPDATE permission on this table.
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (event.site_id,))
        # The visibility owner holds the same lock when it records a stop.
        # Even a worker that already fetched this event must honor it.
        if conn.execute(
            "SELECT 1 FROM grigo_delivery.withdrawals WHERE site_id=%s AND request_id=%s",
            (event.site_id, event.request_id),
        ).fetchone():
            raise Withdrawn("publication cancelled")
        # The initial row lock also serializes the first release for this site.
        conn.execute("INSERT INTO grigo_delivery.active(site_id,generation) VALUES (%s,0) ON CONFLICT DO NOTHING", (event.site_id,))
        current, closed = conn.execute(
            "SELECT generation,reopen_until FROM grigo_delivery.active WHERE site_id=%s FOR UPDATE", (event.site_id,),
        ).fetchone()
        # Control history starts at B's bundled v1. Do not insert from a GET,
        # replace an existing generation or relax the fence for any other site.
        if current == 0 and closed is None and baseline(event.site_id):
            current = 1
        receipt = conn.execute("SELECT digest FROM grigo_delivery.receipts WHERE request_id=%s", (event.request_id,)).fetchone()
        if receipt:
            if receipt[0] != digest:
                raise ValueError("conflicting receipt")
            return
        if current != event.expected_generation:
            raise ValueError("stale generation")
        from packages.split_images import verify_event

        verify_event(event)
        # Alias ownership is permanent across republishes and restores. A
        # conflict rolls back every alias, page and generation in this event.
        for slug in sorted(event.slugs or []):
            claim_address(conn, event.site_id, slug)
        if event.pages is not None:
            pages = [page.model_dump(exclude_none=True) for page in event.pages]
            conn.execute(
                "INSERT INTO grigo_delivery.navigation(site_id,generation,pages) VALUES (%s,%s,%s) "
                "ON CONFLICT (site_id) DO UPDATE SET generation=excluded.generation,pages=excluded.pages",
                (event.site_id, event.generation, Jsonb(pages)),
            )
        conn.execute("UPDATE grigo_delivery.active SET generation=%s,release_id=%s,spec=%s,digest=%s,"
                     "reopen_until=NULL,images=%s WHERE site_id=%s",
                     (event.generation, event.release_id, Jsonb(event.spec.model_dump(exclude_none=True)),
                      digest, Jsonb(event.images or {}), event.site_id))
        conn.execute("INSERT INTO grigo_delivery.receipts(request_id,digest) VALUES (%s,%s)", (event.request_id, digest))


def deliver(control: psycopg.Connection, runtime: psycopg.Connection, request_id: str, *, target: str) -> None:
    """Apply before acknowledging; a crash between steps can be retried."""
    if control.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError("control connection must not have an open transaction")
    error = None
    # Serialize acknowledgements and terminal decisions across worker processes.
    # A retry after a target commit still verifies the existing receipt in apply().
    with control.transaction():
        row = control.execute(
            "SELECT payload,digest,last_error FROM grigo_delivery.outbox "
            "WHERE request_id=%s FOR UPDATE", (request_id,),
        ).fetchone()
        if not row:
            raise LookupError("release not found")
        if row[2] == "Withdrawn":
            raise Withdrawn("publication cancelled")
        if row[2] == "AddressTaken":
            raise AddressTaken("address already claimed")
        if row[2] == "ImageUnavailable":
            raise ImageUnavailable("image retries exhausted")
        event = ReleaseEvent.model_validate(row[0])
        if event.request_id != request_id:
            raise ValueError("request id mismatch")
        try:
            apply(runtime, event, row[1], target=target)
        except (AddressTaken, ImageUnavailable, Withdrawn) as failure:
            error = failure
            # The shared attempt count includes network failures. Only count
            # consecutive image checks, so a connection error resets the streak.
            if isinstance(failure, ImageUnavailable):
                code = {"ImageRetry": "ImageRetry2", "ImageRetry2": "ImageUnavailable"}.get(row[2], "ImageRetry")
            else:
                code = "Withdrawn" if isinstance(failure, Withdrawn) else "AddressTaken"
            retry = code in {"ImageRetry", "ImageRetry2"}
            control.execute(
                "UPDATE grigo_delivery.outbox SET attempts=attempts+1, last_error=%s, "
                "next_attempt_at=CASE WHEN %s THEN clock_timestamp()+interval '2 seconds' "
                "ELSE 'infinity'::timestamptz END WHERE request_id=%s AND NOT delivered",
                (code, retry, request_id),
            )
        else:
            control.execute(
                "UPDATE grigo_delivery.outbox SET delivered=true,last_error=NULL "
                "WHERE request_id=%s AND digest=%s", (request_id, row[1]),
            )
    if error is not None:
        raise error
