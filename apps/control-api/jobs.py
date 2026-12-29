from typing import Literal
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from threading import Lock
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from pydantic import Field, ValidationError
from packages.local import db, get, put, once, owner, CANDIDATE_HASH
from releases import current_generation, proposal_base, spec_hash
from packages.sitespec import (
    A,
    B,
    ID,
    ExistingPage,
    GenerationTimeout,
    InvalidOutput,
    Landing,
    Strict,
    within_edits,
)

router = APIRouter(prefix="/v1/sites/{siteId}", dependencies=[Depends(owner)])
# The request waits for the AI proposal, and CloudFront gives up after 30 seconds by default.
PROPOSAL_SECONDS = 25
# shortcut: one server process, so two first opens pay for one call. Move to a job
# row when several processes serve one site.
PROPOSING = Lock()


def consume_generation(c, site):
    """Limit new model jobs in the same transaction as the idempotency key.

    This local SQLite implementation is not a distributed production quota.
    """
    configured = os.getenv("GRIGO_DAILY_JOB_LIMIT")
    if configured is None:
        return
    try:
        limit = int(configured)
        if limit < 0:
            raise ValueError()
    except ValueError:
        raise HTTPException(503, "Invalid generation limit") from None
    day = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    used = get(c, site, "daily-job-count", day) or 0
    if used >= limit:
        raise HTTPException(429, "Daily generation limit reached")
    put(c, site, "daily-job-count", day, used + 1)


class Running(Strict):
    jobId: str
    status: Literal["running"]


class Question(Strict):
    id: str
    label: str
    text: str
    example: str | None = None
    type: Literal["text", "photo"]


class Done(Strict):
    jobId: str
    status: Literal["succeeded"]
    spec: Landing
    revision: int
    # Only for edits: what the model could not do, in its own words.
    reason: str | None = None
    # Only for a new page: what the first request left out.
    questions: list[Question] | None = None


class Failed(Strict):
    jobId: str
    status: Literal["failed"]
    errorCode: Literal[
        "GENERATION_FAILED", "INVALID_OUTPUT", "GENERATION_TIMEOUT", "CANCELLED"
    ]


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
    # Only when the AI wrote it: what to do, the counted fact and a guess at the cause.
    title: str | None = None
    reason: str | None = None
    about: str | None = None


class Prompt(Strict):
    prompt: str = Field(min_length=1, max_length=2000)


class Edit(Strict):
    revision: int = Field(ge=1)
    spec: Landing
    request: str = Field(min_length=1, max_length=2000)
    selected: ID | None = None


def current(c, site, job):
    """Fail an overdue job on read, so a stopped server cannot leave it running."""
    result = get(c, site, "job", job)
    if result and result["status"] == "running":
        started = result.pop("startedAt", 0)
        if time.time() - started >= float(os.getenv("GRIGO_TIMEOUT", "130")):
            result = dict(jobId=job, status="failed", errorCode="GENERATION_TIMEOUT")
            put(c, site, "job", job, result)
    return result


def view(result):
    """The API response for a stored job."""
    if not result:
        raise HTTPException(404)
    result.pop("baseRelease", None)
    # A reloaded screen continues from the last published edit.
    if published := result.pop("published", None):
        result["spec"] = published
    return result


def save_draft(c, site, job, spec):
    """Replace the site's only draft. The same content keeps its version."""
    draft = get(c, site, "draft", "current") or dict(version=0)
    if (draft.get("jobId"), draft.get("spec")) != (job, spec):
        now = datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds")
        draft = dict(jobId=job, spec=spec, version=draft["version"] + 1, savedAt=now)
        put(c, site, "draft", "current", draft)
    return draft


def finish(site, job, prompt, base_release, edit=None):
    def stopped():
        with db() as c:
            return current(c, site, job)["status"] != "running"

    asks = []
    try:
        time.sleep(float(os.getenv("GRIGO_DELAY", "2")))
        # Do not pay for a model call whose result would be discarded.
        if stopped():
            return
        if os.getenv("GRIGO_ROLE") == "be1":
            if (edit["request"] if edit else prompt) == "mock:fail":
                raise ValueError()
            raw = edit["spec"] if edit else A["spec"]
            reason = "BE1 단독 모드에서는 페이지를 고치지 않습니다." if edit else None
        elif edit:
            from workers.ai.edit import edit as edit_page

            edited = edit_page(**edit, prompt=prompt, stopped=stopped)
            raw, reason = edited["spec"], edited["reason"]
        else:
            from workers.ai.provider import LIVE, generate
            from workers.ai.questions import questions

            raw, reason = generate(prompt, stopped=stopped), None
            # The mock page is a fixed example, so nothing is missing from it.
            if os.getenv("GRIGO_AI_MODE") in LIVE:
                asks = questions(prompt)
        spec = Landing.model_validate(raw).model_dump(exclude_none=True)
        result = dict(jobId=job, status="succeeded", spec=spec, revision=1)
        if reason:
            result["reason"] = reason
        if asks:
            result["questions"] = asks
    except (ValidationError, InvalidOutput):
        result = dict(jobId=job, status="failed", errorCode="INVALID_OUTPUT")
    except GenerationTimeout:
        result = dict(jobId=job, status="failed", errorCode="GENERATION_TIMEOUT")
    except Exception:
        result = dict(jobId=job, status="failed", errorCode="GENERATION_FAILED")
    with db() as c:
        # Late results must not replace a job that timed out or was cancelled.
        if current(c, site, job)["status"] == "running":
            put(c, site, "job", job, {**result, "baseRelease": base_release})
            active = get(c, site, "active", "current")
            # After another publish this result can no longer be published or saved.
            if result["status"] == "succeeded" and base_release == (
                active["releaseId"] if active else None
            ):
                save_draft(c, site, job, result["spec"])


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
        consume_generation(c, siteId)
        result = dict(jobId=job, status="running")
        put(c, siteId, "job", job, dict(result, startedAt=time.time()))
        # Edits need the first request. Kept apart: job rows are API responses.
        put(c, siteId, "job-prompt", job, body.prompt)
        active = get(c, siteId, "active", "current")
        base_release = active["releaseId"] if active else None
        background.add_task(finish, siteId, job, body.prompt, base_release)
        return result

    with db() as c:
        return once(c, siteId, "job", idempotency_key, body.model_dump(), create)


@router.post("/generations/{jobId}/edits", status_code=202, response_model=Running)
def edit(
    siteId: str,
    jobId: str,
    body: Edit,
    background: BackgroundTasks,
    idempotency_key: str = Header(min_length=1),
):
    """Edit an A draft from a request in words. The result is a new job."""
    if siteId != A["siteId"]:
        raise HTTPException(403)
    page = body.spec.model_dump(exclude_none=True)

    def create(new):
        source = current(c, siteId, jobId)
        if not source:
            raise HTTPException(404)
        active = get(c, siteId, "active", "current")
        base_release = active["releaseId"] if active else None
        if (
            source["status"] != "succeeded"
            or body.revision != source["revision"]
            or source.get("baseRelease") != base_release
        ):
            raise HTTPException(409, "invalid job or revision")
        if not within_edits(source["spec"], page):
            raise HTTPException(422, "unexpected edit")
        if body.selected and body.selected not in {b["id"] for b in page["blocks"]}:
            raise HTTPException(422, "unknown selected block")
        consume_generation(c, siteId)
        result = dict(jobId=new, status="running")
        put(c, siteId, "job", new, dict(result, startedAt=time.time()))
        # Drafts saved before this API have no prompt.
        prompt = get(c, siteId, "job-prompt", jobId) or ""
        put(c, siteId, "job-prompt", new, prompt)
        change = dict(spec=page, request=body.request, selected=body.selected)
        background.add_task(finish, siteId, new, prompt, base_release, change)
        return result

    with db() as c:
        key_body = {"jobId": jobId, **body.model_dump()}
        return once(c, siteId, "job", idempotency_key, key_body, create)


@router.get(
    "/generations/{jobId}",
    response_model=Running | Done | Failed,
    response_model_exclude_none=True,
)
def status(siteId: str, jobId: str):
    with db() as c:
        return view(current(c, siteId, jobId))


@router.post(
    "/generations/{jobId}/cancel",
    response_model=Done | Failed,
    response_model_exclude_none=True,
)
def cancel(siteId: str, jobId: str):
    """Stop a running generation or edit. A finished job is returned unchanged."""
    with db() as c:
        job = current(c, siteId, jobId)
        if job and job["status"] == "running":
            # shortcut: a model call already sent is not aborted, only its result is
            # dropped. Abort it if real calls show that this lowers the cost.
            job = dict(jobId=jobId, status="failed", errorCode="CANCELLED")
            put(c, siteId, "job", jobId, job)
        return view(job)


class DraftSave(Strict):
    jobId: str
    revision: int = Field(ge=1)
    spec: Landing
    # The number this screen last received, or 0 when the site has no draft.
    version: int = Field(ge=0)


class Draft(DraftSave):
    savedAt: datetime


@router.get("/draft", response_model=Draft, response_model_exclude_none=True)
def draft(siteId: str):
    """The site's draft, with the revision to publish it with now."""
    if siteId != A["siteId"]:
        raise HTTPException(403)
    with db() as c:
        saved = get(c, siteId, "draft", "current")
        if not saved:
            raise HTTPException(404)
        return {**saved, "revision": get(c, siteId, "job", saved["jobId"])["revision"]}


@router.post("/draft", response_model=Draft, response_model_exclude_none=True)
def update_draft(siteId: str, body: DraftSave):
    """Save edits made on the screen. Sending the same content again is safe."""
    if siteId != A["siteId"]:
        raise HTTPException(403)
    page = body.spec.model_dump(exclude_none=True)
    with db() as c:
        source = current(c, siteId, body.jobId)
        if not source:
            raise HTTPException(404)
        active = get(c, siteId, "active", "current")
        if (
            source["status"] != "succeeded"
            or body.revision != source["revision"]
            or source.get("baseRelease") != (active["releaseId"] if active else None)
        ):
            raise HTTPException(409, "invalid job or revision")
        if not within_edits(source["spec"], page):
            raise HTTPException(422, "unexpected edit")
        saved = get(c, siteId, "draft", "current") or dict(version=0)
        same = (saved.get("jobId"), saved.get("spec")) == (body.jobId, page)
        if not same and body.version != saved["version"]:
            raise HTTPException(409, "draft changed elsewhere")
        return {
            **save_draft(c, siteId, body.jobId, page),
            "revision": source["revision"],
        }


@router.get("/report", response_model=Report)
def report(siteId: str):
    if siteId != B["siteId"]:
        raise HTTPException(404)
    with db() as conn:
        base = proposal_base(conn)
    return dict(
        synthetic=True,
        baseRelease=base or B["baseRelease"],
        **{
            k: B[k]
            for k in (
                "reportId",
                "asOf",
                "timezone",
                "dailyVisitors",
                "payments",
                "incidents",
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
    with db() as conn:
        base = proposal_base(conn)
        if not base:
            generation = get(conn, siteId, "release-generation", "current")
            entry = get(conn, siteId, "release-history", str(generation))
            if entry and entry["requestId"]:
                snapshot = get(conn, siteId, "release-input", entry["requestId"])
                if snapshot and "proposalId" in snapshot["source"]:
                    base = snapshot["baseRelease"]
    ready = dict(
        prepared=True,
        candidateHash=CANDIDATE_HASH,
        baseRelease=base or B["baseRelease"],
        **{k: B[k] for k in ("proposalId", "current", "candidate")},
    )
    from workers.ai.provider import LIVE

    if os.getenv("GRIGO_AI_MODE") not in LIVE:
        return ready
    with PROPOSING:
        with db() as c:
            made = get(c, siteId, "proposal", reportId)
            generation = current_generation(c, siteId)
            base = proposal_base(c)
            if not base:
                applied = get(c, siteId, "release-history", str(generation))
                if made and applied and made["candidateHash"] == applied["specHash"]:
                    return {**made, "baseRelease": ready["baseRelease"]}
                return ready
            ready["baseRelease"] = base
            if made:
                return {**made, "baseRelease": base}
            try:
                consume_generation(c, siteId)
            except HTTPException:
                return ready
        try:
            made = propose(ready)
        except Exception as error:
            # The founder still gets the prepared page, and the next open tries again.
            logging.getLogger(__name__).warning(
                "proposal failed: %s", type(error).__name__
            )
            return ready
        with db() as c:
            put(c, siteId, "proposal", reportId, made)
        return made


def propose(ready):
    from workers.ai.analyze import analyze

    found = analyze(B, ready["current"], seconds=PROPOSAL_SECONDS)
    page = found.pop("spec")
    digest = spec_hash(page)
    return {
        **ready,
        **found,
        "prepared": False,
        "proposalId": "ai-" + digest[:12],
        "candidateHash": digest,
        "candidate": page,
    }
