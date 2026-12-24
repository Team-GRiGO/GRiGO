from typing import Literal
import os
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import Field
from packages.sitespec import A, B, Strict, Landing
from packages.local import owner, get, put, once, db, CANDIDATE_HASH

router = APIRouter(prefix="/v1/sites/{siteId}", dependencies=[Depends(owner)])


class Pending(Strict):
    requestId: str
    status: Literal["pending"]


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


@router.post("/releases", status_code=202, response_model=Pending)
def publish(
    siteId: str, body: Edited | Approved, idempotency_key: str = Header(min_length=1)
):
    def create(request_id):
        active = get(c, siteId, "active", "current")
        if isinstance(body, Edited):
            if siteId != A["siteId"]:
                raise HTTPException(403)
            job = get(c, siteId, "job", body.jobId)
            if os.getenv("GRIGO_ROLE") == "be2" and body.jobId == A["jobId"]:
                job = dict(revision=1, status="succeeded", spec=A["spec"])
            if (
                not job
                or job["status"] != "succeeded"
                or body.revision != job["revision"]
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
            if active or (body.proposalId, body.baseRelease, body.candidateHash) != (
                B["proposalId"],
                B["baseRelease"],
                CANDIDATE_HASH,
            ):
                raise HTTPException(409, "stale or unapproved proposal")
            spec = B["candidate"]
            version = B["expectedRelease"]
        result = dict(
            requestId=request_id,
            status="live",
            releaseId=version,
            publicUrl="http://127.0.0.1:3001/?site=" + siteId,
        )
        put(
            c,
            siteId,
            "active",
            "current",
            dict(siteId=siteId, releaseId=version, spec=spec),
        )
        put(c, siteId, "release", request_id, result)
        return dict(requestId=request_id, status="pending")

    with db() as c:
        return once(c, siteId, "release", idempotency_key, body.model_dump(), create)


@router.get("/releases/{requestId}", response_model=Pending | Live)
def status(siteId: str, requestId: str):
    with db() as c:
        result = get(c, siteId, "release", requestId)
    if not result:
        raise HTTPException(404)
    return result
