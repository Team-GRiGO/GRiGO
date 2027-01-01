import json
import logging
import os
import time
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from pydantic import Field

from packages.incidents import queue_check, settle
from packages.local import blocked, db, get, once, owner, put
from packages.sitespec import ROOT, A, B, Page, Strict, spec_hash, within_edits

router = APIRouter(prefix="/v1/sites/{siteId}", dependencies=[Depends(owner)])
RELEASE_TTL = 30


class Pending(Strict):
    requestId: str
    status: Literal["pending"]


class Failed(Strict):
    requestId: str
    status: Literal["failed"]
    errorCode: str


class Live(Strict):
    requestId: str
    status: Literal["live"]
    releaseId: str
    publicUrl: str


class Edited(Strict):
    baseRelease: str | None = Field(default=None, min_length=1)
    jobId: str
    revision: int = Field(ge=1)
    spec: Page


class Approved(Strict):
    proposalId: str
    candidateHash: str
    baseRelease: str


class Restore(Strict):
    expectedGeneration: int = Field(strict=True, ge=1)
    targetGeneration: int = Field(strict=True, ge=1)
    targetHash: str = Field(pattern="^[0-9a-f]{64}$")


class HistoryEntry(Strict):
    generation: int
    releaseId: str
    specHash: str
    requestId: str | None
    restoredFrom: int | None
    jobId: str | None = None


def public_url(site):
    origin = os.getenv("GRIGO_PUBLIC_ORIGIN", "http://127.0.0.1:3001").removesuffix("/")
    try:
        parsed = urlsplit(origin)
        local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        valid = (
            (parsed.scheme == "https" or (parsed.scheme == "http" and local))
            and parsed.hostname
            and parsed.port != 0
            and parsed.username is None
            and origin == f"{parsed.scheme}://{parsed.netloc}"
            and not parsed.netloc.endswith(":")
            and not any(c.isspace() or c in "\\\\%" for c in origin)
        )
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(503, "Invalid GRIGO_PUBLIC_ORIGIN")
    return f"{origin}/?site={site}"


def active_version(conn, site):
    active = get(conn, site, "active", "current")
    if active:
        return active["releaseId"]
    return B["baseRelease"] if site == B["siteId"] else None


def archive(
    conn,
    site,
    generation,
    version,
    spec,
    request_id=None,
    restored_from=None,
    job_id=None,
):
    entry = HistoryEntry(
        generation=generation,
        releaseId=version,
        specHash=spec_hash(spec),
        requestId=request_id,
        restoredFrom=restored_from,
        jobId=job_id,
    )
    # INSERT only: never replace an earlier generation, even on a retry.
    conn.execute(
        "INSERT INTO records(site,kind,id,data) VALUES (?, 'release-history', ?, ?)",
        (site, str(generation), json.dumps({**entry.model_dump(), "spec": spec})),
    )
    put(conn, site, "release-generation", "current", generation)


def legacy_b():
    return json.loads((ROOT / "fixtures/legacy-b.json").read_text(encoding="utf8"))


def current_generation(conn, site):
    generation = get(conn, site, "release-generation", "current")
    if generation is not None:
        return generation
    # Adopt the local demo baseline and the active version of pre-history databases.
    active = get(conn, site, "active", "current")
    generation = 0
    if site == B["siteId"]:
        baseline = B["current"]
        if active and active["releaseId"] == "v2":
            # Pre-history databases stored only V2. Match the exact d40d49c fixture.
            legacy = legacy_b()
            if active["spec"] == legacy["v2"]:
                baseline = legacy["v1"]
        archive(conn, site, 1, B["baseRelease"], baseline)
        generation = 1
    if active:
        generation += 1
        archive(conn, site, generation, active["releaseId"], active["spec"])
    return generation


def proposal_pages(conn) -> dict:
    """Use the same approved pair for preview and publication, even after a restore."""
    site = B["siteId"]
    # A first visit to the comparison can precede the history screen.
    current_generation(conn, site)
    first = get(conn, site, "release-history", "1")
    if first and first["spec"] != B["current"]:
        legacy = legacy_b()
        if first["spec"] == legacy["v1"] and first["specHash"] == spec_hash(legacy["v1"]):
            return dict(proposalId="legacy-b-01", current=legacy["v1"], candidate=legacy["v2"])
    return B


def proposal_base(conn, generation: int, baseline: dict) -> str | None:
    """Only the original B page, or a verified restore of it, can take a proposal."""
    site = B["siteId"]
    active = get(conn, site, "active", "current")
    if not active:
        return B["baseRelease"]
    if active["spec"] != baseline:
        return None
    entry = get(conn, site, "release-history", str(generation))
    if (
        generation >= 3
        and entry
        and entry["restoredFrom"] is not None
        and entry["releaseId"] == active["releaseId"] == f"v{generation}"
        and entry["spec"] == baseline
        and entry["specHash"] == spec_hash(baseline)
    ):
        return active["releaseId"]
    return None


@router.get("/releases", response_model=list[HistoryEntry])
def history(siteId: str):
    with db() as conn:
        current_generation(conn, siteId)
        rows = conn.execute(
            "SELECT data FROM records WHERE site=? AND kind='release-history' "
            "ORDER BY CAST(id AS INTEGER) DESC",
            (siteId,),
        )
        return [
            {k: v for k, v in json.loads(row[0]).items() if k != "spec"} for row in rows
        ]


def fail(conn, site, request_id, code):
    put(
        conn,
        site,
        "release",
        request_id,
        {
            "requestId": request_id,
            "status": "failed",
            "errorCode": code,
        },
    )


def pending_request(conn, site):
    request_id = get(conn, site, "release-pending", "current")
    if not request_id:
        return None
    result = get(conn, site, "release", request_id)
    if result["status"] != "pending":
        return None
    if os.getenv("GRIGO_SPLIT_DB_TEST") == "1":
        queued = conn.execute("SELECT delivered FROM grigo_delivery.outbox WHERE request_id=?", (request_id,)).fetchone()
        if queued:
            return request_id
    snapshot = get(conn, site, "release-input", request_id)
    if time.time() >= snapshot["deadline"]:
        fail(conn, site, request_id, "PUBLISH_TIMEOUT")
        return None
    return request_id


class Publication(Strict):
    status: Literal["never", "live", "unpublished"]
    reopenUntil: datetime | None


def publication_state(conn, site):
    deadline = get(conn, site, "publication", "reopenUntil")
    if deadline is not None:
        return Publication(
            status="unpublished", reopenUntil=datetime.fromtimestamp(deadline, UTC)
        )
    return Publication(
        status="live" if active_version(conn, site) else "never", reopenUntil=None
    )


@router.get("/publication", response_model=Publication)
def publication(siteId: str):
    with db() as conn:
        return publication_state(conn, siteId)


def change_visibility(site, key, action):
    if site == B["siteId"]:
        raise HTTPException(403, "visibility changes unavailable for founder-b")

    # Split delivery only carries releases. A control-only change would leave
    # the visitor copy and queued deliveries untouched. Reject before once().
    if os.getenv("GRIGO_SPLIT_DB_TEST") == "1":
        raise HTTPException(501, "Visibility changes are unavailable in split DB test mode")

    def change(_):
        pending = pending_request(conn, site)
        state = publication_state(conn, site)
        if action == "unpublish":
            # The same write lock guards finish_publish and its pending check.
            if pending:
                fail(conn, site, pending, "PUBLISH_CANCELLED")
            if state.status == "live":
                put(conn, site, "publication", "reopenUntil", time.time() + 7 * 86400)
        elif state.status != "live":
            if (
                state.reopenUntil is None
                or time.time() >= state.reopenUntil.timestamp()
            ):
                raise HTTPException(409, "publish required")
            if pending:
                raise HTTPException(409, "release in progress")
            put(conn, site, "publication", "reopenUntil", None)
            generation = current_generation(conn, site)
            entry = get(conn, site, "release-history", str(generation))
            if entry:
                queue_check(conn, site, generation, entry["releaseId"], entry["specHash"])
        # In this transaction, so that reopening cannot revive an old approval.
        settle(conn)
        return publication_state(conn, site).model_dump(mode="json")

    with db() as conn:
        return once(conn, site, "publication", key, {"action": action}, change)


VISIBILITY_ERRORS = {501: {"description": "Visibility changes unavailable in split DB test mode"}}


@router.post("/unpublish", response_model=Publication, responses=VISIBILITY_ERRORS)
def unpublish(siteId: str, idempotency_key: str = Header(min_length=1)):
    return change_visibility(siteId, idempotency_key, "unpublish")


@router.post(
    "/reopen",
    response_model=Publication,
    responses={409: {"description": "Publish required or pending"}, **VISIBILITY_ERRORS},
)
def reopen(siteId: str, idempotency_key: str = Header(min_length=1)):
    return change_visibility(siteId, idempotency_key, "reopen")


def activate(conn, site, request_id, snapshot, *, delivered=False):
    spec = snapshot["spec"]
    version = snapshot["releaseId"]
    if spec_hash(spec) != snapshot["specHash"]:
        fail(conn, site, request_id, "HASH_MISMATCH")
        return
    generation = current_generation(conn, site)
    if active_version(conn, site) != snapshot[
        "baseRelease"
    ] or generation != snapshot.get("baseGeneration"):
        fail(conn, site, request_id, "STALE_BASE")
        return
    if os.getenv("GRIGO_SPLIT_DB_TEST") == "1" and not delivered:
        from packages.release_delivery import ReleaseEvent, enqueue

        target = os.getenv("GRIGO_DELIVERY_TARGET", "live")
        if target != os.getenv("GRIGO_RUNTIME_TARGET", "live"):
            raise RuntimeError("delivery target does not match runtime")
        event = ReleaseEvent(request_id=request_id, site_id=site,
                             target=target,
                             expected_generation=generation, generation=generation + 1,
                             release_id=version, spec=spec)
        enqueue(conn.conn, event)
        return
    archive(
        conn,
        site,
        generation + 1,
        version,
        spec,
        request_id,
        snapshot["source"].get("targetGeneration"),
        snapshot["source"].get("jobId"),
    )
    put(
        conn,
        site,
        "active",
        "current",
        {
            "siteId": site,
            "releaseId": version,
            "spec": spec,
        },
    )
    put(conn, site, "publication", "reopenUntil", None)
    queue_check(
        conn, site, generation + 1, version, snapshot["specHash"], snapshot.get("incidentId")
    )
    # The published draft can be edited and published again, but only by a screen
    # that saw this result: other tabs still hold the old revision.
    job_id = snapshot["source"].get("jobId")
    job = get(conn, site, "job", job_id) if job_id else None
    if job:
        put(
            conn,
            site,
            "job",
            job_id,
            {
                **job,
                "baseRelease": version,
                "revision": job["revision"] + 1,
                # Kept beside the generated spec, which still limits allowed edits.
                "published": spec,
            },
        )
    put(
        conn,
        site,
        "release",
        request_id,
        {
            "requestId": request_id,
            "status": "live",
            "releaseId": version,
            "publicUrl": public_url(site),
        },
    )


def finish_publish(site, request_id):
    try:
        time.sleep(float(os.getenv("GRIGO_PUBLISH_DELAY", "0.3")))
        with db() as conn:
            if pending_request(conn, site) != request_id:
                return
            if blocked(conn, site, "publish"):
                fail(conn, site, request_id, "PUBLISH_CANCELLED")
                return
            snapshot = get(conn, site, "release-input", request_id)
            activate(conn, site, request_id, snapshot)
    except Exception as exc:  # noqa: BLE001 - background task boundary, record unexpected failures too
        logging.getLogger(__name__).error(
            "PUBLISH_FAILED request_id=%s error_type=%s", request_id, type(exc).__name__
        )
        # The activation transaction has rolled back before marking the request failed.
        with db() as conn:
            if pending_request(conn, site) == request_id:
                fail(conn, site, request_id, "PUBLISH_FAILED")


def publish_base(conn, site):
    """The release and generation a new release replaces, when one may start now."""
    public_url(site)
    if blocked(conn, site, "publish"):
        raise HTTPException(503, "Publishing is paused by operators")
    if pending_request(conn, site):
        raise HTTPException(409, "release in progress")
    return active_version(conn, site), current_generation(conn, site)


def restore_page(conn, site, body: Restore, generation, request_id):
    """The stored page to restore and its new release ID."""
    if body.expectedGeneration != generation or body.targetGeneration >= generation:
        raise HTTPException(409, "stale generation or invalid target")
    target = get(conn, site, "release-history", str(body.targetGeneration))
    if not target:
        raise HTTPException(404, "unknown generation")
    if (
        target["specHash"] != body.targetHash
        or spec_hash(target["spec"]) != body.targetHash
    ):
        raise HTTPException(409, "restore hash mismatch")
    version = f"v{generation + 1}" if site == B["siteId"] else "a-" + request_id
    return target["spec"], version


def accept(
    conn,
    site,
    request_id,
    background,
    *,
    spec,
    version,
    base,
    generation,
    source,
    incident_id=None,
):
    snapshot = {
        "spec": spec,
        "specHash": spec_hash(spec),
        "baseRelease": base,
        "baseGeneration": generation,
        "releaseId": version,
        "deadline": time.time() + RELEASE_TTL,
        "source": source,
    }
    if incident_id:
        snapshot["incidentId"] = incident_id
    result = {"requestId": request_id, "status": "pending"}
    put(conn, site, "release-input", request_id, snapshot)
    put(conn, site, "release", request_id, result)
    put(conn, site, "release-pending", "current", request_id)
    background.add_task(finish_publish, site, request_id)
    return result


@router.post("/releases", status_code=202, response_model=Pending)
def publish(
    siteId: str,
    body: Edited | Approved | Restore,
    background: BackgroundTasks,
    idempotency_key: str = Header(min_length=1),
):
    def create(request_id):
        base, generation = publish_base(c, siteId)
        if isinstance(body, Restore):
            spec, version = restore_page(c, siteId, body, generation, request_id)
        elif isinstance(body, Edited):
            if siteId == B["siteId"]:
                raise HTTPException(403)
            job = get(c, siteId, "job", body.jobId)
            if (
                not job
                and os.getenv("GRIGO_ROLE") == "be2"
                and siteId == A["siteId"]
                and body.jobId == A["jobId"]
            ):
                job = {
                    "jobId": body.jobId,
                    "revision": 1,
                    "status": "succeeded",
                    "spec": A["spec"],
                }
                put(c, siteId, "job", body.jobId, job)
            if (
                not job
                or job["status"] != "succeeded"
                or body.revision != job["revision"]
                or (body.baseRelease or job.get("baseRelease")) != base
            ):
                raise HTTPException(409, "invalid job or revision")
            spec = body.spec.model_dump(exclude_none=True)
            if not within_edits(job["spec"], spec):
                raise HTTPException(422, "unexpected edit")
            version = "a-" + request_id
        else:
            if siteId != B["siteId"]:
                raise HTTPException(403)
            # Only pages the server showed the founder: the prepared one and the AI one.
            pages = proposal_pages(c)
            offers = {(pages["proposalId"], spec_hash(pages["candidate"])): pages["candidate"]}
            made = get(c, siteId, "proposal", B["reportId"])
            if made and made["current"] == pages["current"]:
                offers[made["proposalId"], made["candidateHash"]] = made["candidate"]
            spec = offers.get((body.proposalId, body.candidateHash))
            if (
                not spec
                or spec_hash(spec) != body.candidateHash
                or body.baseRelease != base
                or base != proposal_base(c, generation, pages["current"])
            ):
                raise HTTPException(409, "stale or unapproved proposal")
            version = f"v{generation + 1}"
        return accept(
            c, siteId, request_id, background,
            spec=spec, version=version, base=base, generation=generation,
            source=body.model_dump(exclude={"spec"}),
        )

    with db() as c:
        fields = body.model_dump()
        if isinstance(body, Edited) and body.baseRelease is None:
            fields.pop("baseRelease")
        return once(c, siteId, "release", idempotency_key, fields, create)


@router.get("/releases/{requestId}", response_model=Pending | Live | Failed)
def status(siteId: str, requestId: str):
    with db() as c:
        pending_request(c, siteId)
        result = get(c, siteId, "release", requestId)
        if result and result["status"] == "pending" and os.getenv("GRIGO_SPLIT_DB_TEST") == "1":
            receipt = c.execute("SELECT delivered FROM grigo_delivery.outbox WHERE request_id=?", (requestId,)).fetchone()
            if receipt and receipt[0]:
                snapshot = get(c, siteId, "release-input", requestId)
                activate(c, siteId, requestId, snapshot, delivered=True)
                result = get(c, siteId, "release", requestId)
    if not result:
        raise HTTPException(404)
    if result["status"] == "live":
        result["publicUrl"] = public_url(siteId)
    return result
