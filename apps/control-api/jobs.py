from typing import Literal
import os
import time
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from pydantic import Field, ValidationError
from packages.local import db, get, put, once, owner, CANDIDATE_HASH
from packages.sitespec import (
    A,
    B,
    ExistingPage,
    GenerationTimeout,
    InvalidOutput,
    Landing,
    Strict,
)

router = APIRouter(prefix="/v1/sites/{siteId}", dependencies=[Depends(owner)])


class Running(Strict):
    jobId: str
    status: Literal["running"]


class Done(Strict):
    jobId: str
    status: Literal["succeeded"]
    spec: Landing
    revision: int


class Failed(Strict):
    jobId: str
    status: Literal["failed"]
    errorCode: Literal["GENERATION_FAILED", "INVALID_OUTPUT", "GENERATION_TIMEOUT"]


class Report(Strict):
    synthetic: bool
    reportId: str
    asOf: str
    timezone: str
    dailyVisitors: list[int]
    payments: int
    incidents: dict[str, int]
    baseRelease: str


class Proposal(Strict):
    prepared: bool
    candidateHash: str
    proposalId: str
    baseRelease: str
    current: ExistingPage
    candidate: ExistingPage


class Prompt(Strict):
    prompt: str = Field(min_length=1, max_length=2000)


def current(c, site, job):
    """Fail an overdue job on read, so a stopped server cannot leave it running."""
    result = get(c, site, "job", job)
    if result and result["status"] == "running":
        started = result.pop("startedAt", 0)
        if time.time() - started >= float(os.getenv("GRIGO_TIMEOUT", "130")):
            result = dict(jobId=job, status="failed", errorCode="GENERATION_TIMEOUT")
            put(c, site, "job", job, result)
    return result


def finish(site, job, prompt, base_release):
    try:
        time.sleep(float(os.getenv("GRIGO_DELAY", "2")))
        with db() as c:
            # Do not pay for a model call whose result would be discarded.
            if current(c, site, job)["status"] != "running":
                return
        if os.getenv("GRIGO_ROLE") == "be1":
            if prompt == "mock:fail":
                raise ValueError()
            raw = A["spec"]
        else:
            from workers.ai.provider import generate

            raw = generate(prompt)
        spec = Landing.model_validate(raw).model_dump(exclude_none=True)
        result = dict(jobId=job, status="succeeded", spec=spec, revision=1)
    except (ValidationError, InvalidOutput):
        result = dict(jobId=job, status="failed", errorCode="INVALID_OUTPUT")
    except GenerationTimeout:
        result = dict(jobId=job, status="failed", errorCode="GENERATION_TIMEOUT")
    except Exception:
        result = dict(jobId=job, status="failed", errorCode="GENERATION_FAILED")
    with db() as c:
        # Late results must not replace a job already reported as timed out.
        if current(c, site, job)["status"] == "running":
            put(c, site, "job", job, {**result, "baseRelease": base_release})


@router.post("/generations", status_code=202, response_model=Running)
def generate(
    siteId: str,
    body: Prompt,
    background: BackgroundTasks,
    idempotency_key: str = Header(min_length=1),
):
    if siteId != A["siteId"]:
        raise HTTPException(403)

    def create(job):
        result = dict(jobId=job, status="running")
        put(c, siteId, "job", job, dict(result, startedAt=time.time()))
        active = get(c, siteId, "active", "current")
        base_release = active["releaseId"] if active else None
        background.add_task(finish, siteId, job, body.prompt, base_release)
        return result

    with db() as c:
        return once(c, siteId, "job", idempotency_key, body.model_dump(), create)


@router.get(
    "/generations/{jobId}",
    response_model=Running | Done | Failed,
    response_model_exclude_none=True,
)
def status(siteId: str, jobId: str):
    with db() as c:
        result = current(c, siteId, jobId)
    if not result:
        raise HTTPException(404)
    result.pop("baseRelease", None)
    # A reloaded screen continues from the last published edit.
    if published := result.pop("published", None):
        result["spec"] = published
    return result


@router.get("/report", response_model=Report)
def report(siteId: str):
    if siteId != B["siteId"]:
        raise HTTPException(404)
    return dict(
        synthetic=True,
        **{
            k: B[k]
            for k in (
                "reportId",
                "asOf",
                "timezone",
                "dailyVisitors",
                "payments",
                "incidents",
                "baseRelease",
            )
        },
    )


@router.get(
    "/reports/{reportId}/proposal",
    response_model=Proposal,
    response_model_exclude_none=True,
)
def proposal(siteId: str, reportId: str):
    if (siteId, reportId) != (B["siteId"], B["reportId"]):
        raise HTTPException(404)
    return dict(
        prepared=True,
        candidateHash=CANDIDATE_HASH,
        **{k: B[k] for k in ("proposalId", "baseRelease", "current", "candidate")},
    )
