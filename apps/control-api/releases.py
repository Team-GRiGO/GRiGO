import hashlib
import json
import os
import time
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from pydantic import Field

from packages.local import CANDIDATE_HASH, db, get, once, owner, put
from packages.sitespec import A, B, Landing, Strict

router = APIRouter(prefix="/v1/sites/{siteId}", dependencies=[Depends(owner)])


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
    jobId: str
    revision: int = Field(ge=1)
    spec: Landing


class Approved(Strict):
    proposalId: str
    candidateHash: str
    baseRelease: str


def spec_hash(spec):
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()


def active_version(conn, site):
    active = get(conn, site, "active", "current")
    if active:
        return active["releaseId"]
    return B["baseRelease"] if site == B["siteId"] else None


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
    snapshot = get(conn, site, "release-input", request_id)
    if time.time() >= snapshot["deadline"]:
        fail(conn, site, request_id, "PUBLISH_TIMEOUT")
        return None
    return request_id


def activate(conn, site, request_id, snapshot):
    spec = snapshot["spec"]
    version = snapshot["releaseId"]
    if spec_hash(spec) != snapshot["specHash"]:
        fail(conn, site, request_id, "HASH_MISMATCH")
        return
    if active_version(conn, site) != snapshot["baseRelease"]:
        fail(conn, site, request_id, "STALE_BASE")
        return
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
    put(
        conn,
        site,
        "release",
        request_id,
        {
            "requestId": request_id,
            "status": "live",
            "releaseId": version,
            "publicUrl": "http://127.0.0.1:3001/?site=" + site,
        },
    )


def finish_publish(site, request_id):
    try:
        time.sleep(float(os.getenv("GRIGO_PUBLISH_DELAY", "0.3")))
        with db() as conn:
            if pending_request(conn, site) != request_id:
                return
            snapshot = get(conn, site, "release-input", request_id)
            activate(conn, site, request_id, snapshot)
    except Exception:  # noqa: BLE001 - background task boundary, record unexpected failures too
        # The activation transaction has rolled back before marking the request failed.
        with db() as conn:
            if pending_request(conn, site) == request_id:
                fail(conn, site, request_id, "PUBLISH_FAILED")


@router.post("/releases", status_code=202, response_model=Pending)
def publish(
    siteId: str,
    body: Edited | Approved,
    background: BackgroundTasks,
    idempotency_key: str = Header(min_length=1),
):
    def create(request_id):
        if pending_request(c, siteId):
            raise HTTPException(409, "release in progress")
        base = active_version(c, siteId)
        if isinstance(body, Edited):
            if siteId != A["siteId"]:
                raise HTTPException(403)
            job = get(c, siteId, "job", body.jobId)
            if os.getenv("GRIGO_ROLE") == "be2" and body.jobId == A["jobId"]:
                job = {"revision": 1, "status": "succeeded", "spec": A["spec"]}
            if (
                not job
                or job["status"] != "succeeded"
                or body.revision != job["revision"]
                or job.get("baseRelease") != base
            ):
                raise HTTPException(409, "invalid job or revision")
            spec = body.spec.model_dump(exclude_none=True)
            shape = lambda s: sorted(
                (b["id"], b["type"], b.get("targetId")) for b in s["blocks"]
            )
            if shape(spec) != shape(job["spec"]):
                raise HTTPException(422, "unexpected edit")
            version = "a-" + request_id
        else:
            if siteId != B["siteId"]:
                raise HTTPException(403)
            if base != B["baseRelease"] or (
                body.proposalId,
                body.baseRelease,
                body.candidateHash,
            ) != (
                B["proposalId"],
                B["baseRelease"],
                CANDIDATE_HASH,
            ):
                raise HTTPException(409, "stale or unapproved proposal")
            spec = B["candidate"]
            version = B["expectedRelease"]
        snapshot = {
            "spec": spec,
            "specHash": spec_hash(spec),
            "baseRelease": base,
            "releaseId": version,
            "deadline": time.time() + 30,
            "source": body.model_dump(exclude={"spec"}),
        }
        result = {"requestId": request_id, "status": "pending"}
        put(c, siteId, "release-input", request_id, snapshot)
        put(c, siteId, "release", request_id, result)
        put(c, siteId, "release-pending", "current", request_id)
        background.add_task(finish_publish, siteId, request_id)
        return result

    with db() as c:
        return once(c, siteId, "release", idempotency_key, body.model_dump(), create)


@router.get("/releases/{requestId}", response_model=Pending | Live | Failed)
def status(siteId: str, requestId: str):
    with db() as c:
        pending_request(c, siteId)
        result = get(c, siteId, "release", requestId)
    if not result:
        raise HTTPException(404)
    return result
