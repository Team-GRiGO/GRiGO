import asyncio
import base64
import json
import logging
import os
import random
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
from threading import Event, Lock, Thread
from typing import Annotated, Literal
from uuid import uuid4
from weakref import WeakKeyDictionary

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from files import attached
from pydantic import Field, ValidationError
from releases import current_generation, pending_request, proposal_pages, spec_hash

from packages import credits, forms, marketplace, section_images
from packages.conversions import generation_accepted
from packages.generation import Notes
from packages.generation import checked as checked_notes
from packages.job_runs import active as execution_active
from packages.job_runs import execution, owns, running
from packages.local import blocked, db, get, once, owner, put
from packages.login import Founder
from packages.page_links import guard_write
from packages.sitespec import (
    ID,
    within_edits,
    PAGE,
    A,
    B,
    ExistingPage,
    GenerationTimeout,
    InvalidOutput,
    NotPageRequest,
    Page,
    Strict,
)
from packages.stock_photos import (
    check_page_changes,
    check_photo_edit,
    require_available,
    require_receipt,
)
from packages.visit_summary import click_line, summarize
from packages.visits import (
    KST,
    can_advise,
    journey,
    live_page,
    move_target,
    week_visitors,
    collecting,
    set_collecting,
    split,
    visit_detail,
    visit_report,
    visit_store,
)
from packages.workspaces import owned_ids
from workers.ai.sections.legacy import needs_migration


@asynccontextmanager
async def lifespan(_):
    # Check before starting even the recovery worker. EC2 keeps its team-only
    # default. This also protects a future rollout that removes the restriction.
    try:
        generation_limits()
    except ValueError as exc:
        raise RuntimeError(str(exc)) from None
    stopped = Event()
    worker = Thread(target=recover_loop, args=(stopped,), name="ai-recovery", daemon=True)
    worker.start()
    try:
        yield
    finally:
        stopped.set()
        await asyncio.to_thread(worker.join)
        # Recovered work has no HTTP request for the server to drain.
        await asyncio.gather(*(asyncio.wrap_future(job) for job in set(WORKING)), return_exceptions=True)


router = APIRouter(prefix="/v1/sites/{siteId}", dependencies=[Depends(owner)], lifespan=lifespan)
FileIds = Annotated[list[str], Field(min_length=1, max_length=5)]
# The request waits for the AI proposal, and CloudFront gives up after 30 seconds by default.
PROPOSAL_SECONDS = 25
# shortcut: one server process, so two first opens pay for one call. Move to a job
# row when several processes serve one site.
PROPOSING: dict[str, Future] = {}
SITE_JOBS = 2  # generations and edits one owner can run at once
Caller = Annotated[Founder | None, Depends(owner)]
# AI jobs wait on the model for seconds. In the default pool they would take the threads
# that answer every other request, public pages included.
JOBS = 20  # generations and edits all sites can run at once
POOL = ThreadPoolExecutor(JOBS, "ai-job")
# Jobs holding a thread. A cancelled job holds its thread until the model answers, so
# stored jobs cannot tell whether POOL is full.
WORKING: set[Future] = set()
# Never keep a future alive just to remember which owner it counts against.
WORKER_IDS: WeakKeyDictionary[Future, tuple[str, str]] = WeakKeyDictionary()
LEASE_SECONDS = 45
RECOVERIES = 3  # Bound work that repeatedly kills a worker before it can finish.
ACCEPTING = Lock()
# Questions wait in the default pool of 40 threads, which also serves public pages.
QUESTIONS = 10  # questions all sites can write at once
# Sites whose questions are being written now, once per request.
# shortcut: counted in this process only. Store it when the API runs in several.
ASKING: list[str] = []
ASKING_LOCK = Lock()


class Preference(Strict):
    unit: Literal["task", "month"]
    reason: str = Field(min_length=1, max_length=200, pattern=r"\S")


@router.get("/credits")
def credit_summary(siteId: str, caller: Caller):
    with db() as c:
        for job in get(c, siteId, "running-jobs", "current") or []:
            current(c, siteId, job)
        credits.recover_recommendations(c, siteId)
        return credits.summary(c, siteId, caller)


@router.post("/credits/preference")
def preference(siteId: str, body: Preference):
    with db() as c:
        put(c, siteId, "credits", "preference", body.model_dump())
        return body




def quota_sites(c, site, caller):
    # Keep counters on each site so jobs started before this change count too.
    if caller is None:  # Local dev-* bearer tokens have one fixed site.
        return [site]
    return owned_ids(c, caller.userId, caller.siteId)


def generation_limits():
    """A live model behind unrestricted founder OAuth requires both caps."""
    from workers.ai.provider import LIVE

    required = (
        os.getenv("GRIGO_AI_MODE") in LIVE
        and os.getenv("GRIGO_FOUNDER_AUTH_MODE") == "oauth"
        and "GRIGO_TEAM_USER_IDS" not in os.environ
    )

    def limit(name):
        raw = os.getenv(name)
        if raw is None and not required:
            return None
        if not raw or not raw.isascii() or not raw.isdecimal():
            raise ValueError(f"Set {name} to a non-negative daily request limit")
        return int(raw)

    return limit("GRIGO_DAILY_JOB_LIMIT"), limit("GRIGO_DAILY_TOTAL_JOB_LIMIT")


def consume_generation(c, site, counter="", *, sites=None):
    """Reserve one new request under the same writer lock as the idempotency key."""
    if blocked(c, site, "ai"):
        raise HTTPException(503, "AI requests are paused by operators")
    try:
        limit, total = generation_limits()
    except ValueError:
        raise HTTPException(503, "Invalid generation limit") from None
    if limit is None and total is None:
        return

    day = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    key = day + counter
    if total is not None:
        # Count the same rows as the previous version, including its writes
        # during a rolling deploy. Questions and forms also use this shared cap.
        rows = c.execute(
            "SELECT data FROM records WHERE kind='daily-job-count' AND id IN (?,?,?)",
            (day, day + "-questions", day + "-forms"),
        )
        if sum(json.loads(data) for (data,) in rows) >= total:
            raise HTTPException(429, "Daily service generation limit reached")
    counts = {owned: get(c, owned, "daily-job-count", key) or 0 for owned in sites or [site]}
    if limit is not None and sum(counts.values()) >= limit:
        raise HTTPException(429, "Daily generation limit reached")
    put(c, site, "daily-job-count", key, counts[site] + 1)


@contextmanager
def accepting(background):
    """db() and start(*args), which runs finish(*args) in POOL once the job is stored.

    The job does not depend on the request, which may fail or be dropped while answering.
    """
    waiting = []
    dispatch = []
    with ACCEPTING:
        with db() as c:
            yield c, lambda *args: waiting.append(args)
            for site, job, *args in waiting:
                if args:
                    save_input(c, site, job, *args)
                token = uuid4().hex
                put(c, site, "job-run", job, token)
                put(c, site, "job-lease", job, time.time() + LEASE_SECONDS)
                dispatch.append((token, site, job, *args))
        for token, *args in dispatch:
            try:
                job = POOL.submit(run_owned, token, *args)
            except Exception:
                with db() as c:
                    release_lease(c, args[0], args[1], token)
                raise
            track(job, args[0], args[1])
            background.add_task(wait, job)


def track(future, site, job):
    # Both normal dispatch and recovery register under ACCEPTING.
    WORKER_IDS[future] = site, job
    WORKING.add(future)
    future.add_done_callback(WORKING.discard)


def executing_slots(c):
    # A missed heartbeat revokes the right to save, not an in-flight model
    # call. Count it once alongside the DB lease, even after another process
    # prunes running-jobs. A queued or completed future adds no local slot.
    slots = {WORKER_IDS[f] for f in WORKING.copy() if f in WORKER_IDS and f.running()}
    leases = c.execute("SELECT site,id,data FROM records WHERE kind='job-lease'")
    now = time.time()
    slots.update((site, job) for site, job, data in leases if json.loads(data) > now)
    return slots


def release_lease(c, site, job, token=None):
    if owns(c, site, job, token):
        c.execute("DELETE FROM records WHERE site=? AND kind='job-lease' AND id=?", (site, job))
        if (get(c, site, "job", job) or {}).get("status") in ("succeeded", "failed"):
            c.execute("DELETE FROM records WHERE site=? AND kind='job-run' AND id=?", (site, job))


def renew_lease(c, site, job, token=None):
    until = get(c, site, "job-lease", job)
    if not owns(c, site, job, token) or until is None or until <= time.time():
        return False  # An expired worker must not resurrect its lease.
    put(c, site, "job-lease", job, time.time() + LEASE_SECONDS)
    return True


def heartbeat(site, job, stopped, token=None):
    while not stopped.wait(LEASE_SECONDS / 3):
        try:
            with db() as c:
                if not renew_lease(c, site, job, token):
                    return
        except Exception:
            logging.getLogger(__name__).exception("job lease renewal failed")


def _database_busy(error):
    return isinstance(error, HTTPException) and error.status_code == 503 and error.detail == "DATABASE_BUSY"


def run_job(site, job, *args):
    stopped = Event()
    run = execution.get()
    token = run[2] if run else None
    pulse = Thread(target=heartbeat, args=(site, job, stopped, token), daemon=True)
    try:
        pulse.start()
        finish(site, job, *args)
    finally:
        stopped.set()
        if pulse.ident is not None:
            pulse.join()
        try:
            with db() as c:
                release_lease(c, site, job, token)
        except HTTPException as error:
            if not _database_busy(error):
                raise
            logging.getLogger(__name__).warning("job lease release deferred: DATABASE_BUSY")


def run_owned(token, site, job, *args):
    with running(site, job, token):
        run_job(site, job, *args)


def job_settings():
    return {name: os.getenv(name) for name in
            ("GRIGO_AI_MODE", "GRIGO_AI_MODEL", "GRIGO_AI_REGION", "GRIGO_SECTIONS", "GRIGO_ROLE")}


def save_input(c, site, job, prompt, base, draft, edit=None, files=(), asked=False):
    attachments = [dict(name=name, **({"image": base64.b64encode(value).decode()}
                   if isinstance(value, bytes) else {"text": value})) for name, value in files]
    put(c, site, "job-input", job, dict(prompt=prompt, base=base, draft=draft, edit=edit,
                                      files=attachments, asked=asked, settings=job_settings()))


def discard_input(c, site, job):
    c.execute("DELETE FROM records WHERE site=? AND kind='job-input' AND id=?", (site, job))
    c.execute("DELETE FROM records WHERE site=? AND kind='job-call' AND id>=? AND id<?",
              (site, job + ":", job + ";"))


def fail_recovery(c, site, job, reason):
    put(c, site, "job", job, dict(jobId=job, status="failed", errorCode="GENERATION_FAILED"))
    meta = get(c, site, "job-meta", job) or {}
    put(c, site, "job-meta", job, {**meta, "recovery": reason})
    credits.settle(c, site, job, False)
    discard_input(c, site, job)
    release_lease(c, site, job)


def recover_jobs():
    """Claim abandoned snapshots atomically, without charging the daily counter again."""
    with ACCEPTING:
        waiting = []
        with db() as c:
            executing = executing_slots(c)
            available = JOBS - max(len(WORKING), len(executing))
            rows = c.execute("SELECT site,id FROM records WHERE kind='job-input' ORDER BY site,id").fetchall()
            for site, job in rows:
                c.execute("SAVEPOINT recover_job")
                try:
                    item = get(c, site, "job", job)
                    if not item or item["status"] != "running":
                        discard_input(c, site, job)
                        if (get(c, site, "job-lease", job) or 0) <= time.time():
                            release_lease(c, site, job)
                        continue
                    if available <= 0 or (site, job) in executing:
                        continue
                    snapshot = get(c, site, "job-input", job)
                    if snapshot["settings"] != job_settings():
                        fail_recovery(c, site, job, "SETTINGS_CHANGED")
                        continue
                    if snapshot.get("recoveries", 0) >= RECOVERIES:
                        fail_recovery(c, site, job, "RECOVERY_LIMIT")
                        continue
                    files = [(f["name"], base64.b64decode(f["image"], validate=True) if "image" in f else f["text"])
                             for f in snapshot["files"]]
                    snapshot["recoveries"] = snapshot.get("recoveries", 0) + 1
                    put(c, site, "job-input", job, snapshot)
                    token = uuid4().hex
                    put(c, site, "job-run", job, token)
                    put(c, site, "job-lease", job, time.time() + LEASE_SECONDS)
                    args = (token, site, job, snapshot["prompt"], snapshot["base"], snapshot["draft"],
                            snapshot["edit"], files, snapshot["asked"])
                except Exception as error:
                    c.execute("ROLLBACK TO SAVEPOINT recover_job")
                    logging.getLogger(__name__).warning("invalid recovery input: %s", type(error).__name__)
                    fail_recovery(c, site, job, "INVALID_RECOVERY_INPUT")
                    continue
                finally:
                    c.execute("RELEASE SAVEPOINT recover_job")
                waiting.append(args)
                available -= 1
        for token, site, job, *args in waiting:
            try:
                future = POOL.submit(run_owned, token, site, job, *args)
            except Exception:
                with db() as c:
                    release_lease(c, site, job, token)
                raise
            track(future, site, job)


def recover_loop(stopped):
    while not stopped.is_set():
        try:
            recover_jobs()
        except Exception:
            logging.getLogger(__name__).exception("AI job recovery failed")
        stopped.wait(5)


def holding_slot(c, site, job):
    item = current(c, site, job)
    until = get(c, site, "job-lease", job)
    return bool(item and item["status"] == "running") or (
        until is not None and until > time.time()
    )


def reserved_slots(c, executing):
    reserved = executing.copy()
    rows = c.execute(
        "SELECT snapshot.site,snapshot.id,job.data FROM records AS snapshot "
        "JOIN records AS job ON job.site=snapshot.site AND job.id=snapshot.id AND job.kind='job' "
        "WHERE snapshot.kind='job-input'"
    ).fetchall()
    # New traffic must not take the places of accepted jobs waiting for recovery.
    reserved.update((site, job) for site, job, data in rows if json.loads(data)["status"] == "running")
    return len(reserved)


def claim(c, site, job, sites=None):
    """Take one of the owner's job slots in the transaction that stores the job.

    A cancelled job still holds its slot until the worker releases its lease.
    """
    # A job waiting for a thread would use up its time limit before it starts.
    executing = executing_slots(c)
    if len(WORKING) >= JOBS or reserved_slots(c, executing) >= JOBS:
        raise HTTPException(429, "Too many running jobs on the service")
    running = 0
    draining = False
    local_ids = []
    for owned in sites or [site]:
        ids = get(c, owned, "running-jobs", "current") or []
        active = [i for i in ids if (owned, i) in executing or holding_slot(c, owned, i)]
        active.extend(i for s, i in executing if s == owned and i not in ids)
        draining |= any(
            (get(c, owned, "job", i) or {}).get("errorCode") == "CANCELLED"
            for i in active
        )
        running += len(active)
        if running >= SITE_JOBS:
            raise HTTPException(429, "CANCELLED_JOBS_DRAINING" if draining else "Too many running jobs")
        if owned == site:
            local_ids = active
    put(c, site, "running-jobs", "current", [*local_ids, job])


class Running(Strict):
    jobId: str
    status: Literal["running"]


class PublishedDraft(Strict):
    releaseId: str
    jobId: str


class Question(Strict):
    id: str
    label: str
    text: str
    example: str | None = None
    # Answers to pick from. Only for questions asked before the page is made.
    options: list[str] | None = None
    type: Literal["text", "photo"]


class Asked(Strict):
    questions: list[Question]
    errorCode: Literal["NOT_PAGE_REQUEST"] | None = None


class Done(Strict):
    notes: Notes | None = None
    restoredRevision: int | None = None
    restoredBase: str | None = None
    conflict: PublishedDraft | None = None
    jobId: str
    status: Literal["succeeded"]
    spec: Page
    revision: int
    # What the model could not do, in its own words.
    reason: str | None = None
    # The request asked for a form. The page is unchanged there: see POST /forms/proposal.
    form: bool | None = None
    # Only for a new page: what the first request left out.
    questions: list[Question] | None = None


class Failed(Strict):
    jobId: str
    status: Literal["failed"]
    errorCode: Literal[
        "GENERATION_FAILED",
        "INVALID_OUTPUT",
        "STOCK_PHOTO_UNAVAILABLE",
        "STOCK_PHOTO_CHECK_FAILED",
        "GENERATION_TIMEOUT",
        "CANCELLED",
        "NOT_PAGE_REQUEST",
    ]


class Cta(Strict):
    seen: int
    clicked: int


class Part(Strict):
    name: str
    seen: int


class Reaction(Strict):
    """Numbers of people on one day. reach follows the page order."""

    cta: Cta | None = None
    reach: list[Part] | None = None


class Report(Reaction):
    journey: dict | None = None
    synthetic: bool
    reportId: str
    asOf: str
    timezone: str
    dailyVisitors: list[int]
    # Only in the prepared report of founder B.
    payments: int | None = None
    incidents: dict[str, int] | None = None
    baseRelease: str
    siteName: str | None = None
    # The day before, when it can be compared.
    before: Reaction | None = None


class ButtonStat(Strict):
    blockId: str
    name: str
    seen: int
    clicked: int


class HourStat(Strict):
    hour: int
    visitors: int


class ReleaseStat(Strict):
    releaseId: str
    current: bool
    visitors: int
    clicked: int
    firstDay: str | None = None
    lastDay: str | None = None


class ReportDetail(Strict):
    days: Literal[7, 30]
    asOf: str
    timezone: str
    baseRelease: str
    totalVisitorDays: int
    hourlyVisitorDays: int
    dailyVisitors: list[int]
    reach: list[Part] | None = None
    cta: Cta | None = None
    buttons: list[ButtonStat]
    hourly: list[HourStat]
    releases: list[ReleaseStat]


class Collect(Strict):
    collect: bool


class Proposal(Strict):
    prepared: bool
    candidateHash: str
    proposalId: str
    baseRelease: str
    current: ExistingPage | Page
    candidate: ExistingPage | Page
    # Only when the AI wrote it: what to do, the counted fact and a guess at the cause.
    title: str | None = None
    reason: str | None = None
    about: str | None = None


class Prompt(Strict):
    prompt: str = Field(min_length=1, max_length=2000)
    fileIds: FileIds | None = None


class Generate(Prompt):
    version: int | None = Field(default=None, ge=0)
    # The questions were asked before this request, so the result asks nothing more.
    asked: bool = False


class Edit(Strict):
    version: int | None = Field(default=None, ge=0)
    baseRelease: str | None = Field(default=None, min_length=1)
    revision: int = Field(ge=1)
    spec: Page
    request: str = Field(min_length=1, max_length=2000)
    selected: ID | None = None
    fileIds: FileIds | None = None


def overdue(job):
    started = job.get("startedAt", 0)
    return time.time() - started >= float(os.getenv("GRIGO_TIMEOUT", "130"))


def expired(c, site, job, item):
    if c.execute("SELECT 1 FROM records WHERE site=? AND kind='job-input' AND id=?", (site, job)).fetchone():
        return False  # The recovery worker owns expiration for persisted inputs.
    until = get(c, site, "job-lease", job)
    return until <= time.time() if until is not None else overdue(item)


def current(c, site, job):
    """Expire abandoned jobs; elapsed time alone cannot expire a live worker."""
    result = get(c, site, "job", job)
    if result and result["status"] == "running":
        if expired(c, site, job, result):
            result = dict(jobId=job, status="failed", errorCode="GENERATION_TIMEOUT")
            put(c, site, "job", job, result)
            credits.settle(c, site, job, False)
        result.pop("startedAt", None)
    until = get(c, site, "job-lease", job)
    if until is not None and until <= time.time():
        release_lease(c, site, job)
    return result


def view(c, site, result):
    """The API response for a stored job."""
    if not result:
        raise HTTPException(404)
    result.pop("baseRelease", None)
    if result["status"] == "succeeded":
        notes = (get(c, site, "job-meta", result["jobId"]) or {}).get("notes")
        if notes:
            result["notes"] = notes
    # A reloaded screen continues from the last published edit.
    if published := result.pop("published", None):
        result["spec"] = published
    return result


def draft_version(c, site, expected=None):
    version = (get(c, site, "draft", "current") or dict(version=0))["version"]
    if expected is not None and expected != version:
        raise HTTPException(409, "draft changed elsewhere")
    return version


def saved_draft(c, site):
    draft = get(c, site, "draft", "current")
    if not draft:
        return None
    draft["revision"] = get(c, site, "job", draft["jobId"])["revision"]
    # A new draft changes version. Publishing the same job changes revision.
    choice = get(c, site, "draft", "confirmation")
    if choice and all(choice[key] == draft[key] for key in ("jobId", "version", "revision")):
        draft["baseRelease"] = choice["baseRelease"]
    return draft


def save_draft(c, site, job, spec, *, submitted=None, original=None):
    """A confirmed change of publication base counts as a draft change."""
    # A new AI job only needs the previous version, never the previous choice.
    old = (saved_draft(c, site) if submitted else get(c, site, "draft", "current")) or dict(version=0)
    base = submitted.baseRelease if submitted else None
    replay = (old.get("jobId"), old.get("spec"), old.get("baseRelease")) == (job, spec, base)
    if submitted:
        # A stale tab must reload before it can reason about a photo which
        # may have been replaced. Exact retries still verify the receipt.
        if not replay and submitted.version != old["version"]:
            raise HTTPException(409, "draft changed elsewhere")
        saved = old.get("spec") if old.get("jobId") == job else None
        if not section_images.editable(c, site, original, spec, saved_draft=saved):
            raise HTTPException(422, "unexpected edit")
        check_page_changes(saved, spec)
    if replay:
        return old
    now = datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds")
    draft = dict(jobId=job, spec=spec, version=old["version"] + 1, savedAt=now)
    # Keep the original strict draft record readable by a rolled-back API.
    put(c, site, "draft", "current", draft)
    if submitted:
        section_images.free_unused_pins(c, site)
    if base is not None:
        choice = dict(jobId=job, version=draft["version"], revision=submitted.revision, baseRelease=base)
        put(c, site, "draft", "confirmation", choice)
        draft["baseRelease"] = base
    return draft


def finish(site, job, prompt, base_release, draft_base, edit=None, files=(), asked=False):
    with credits.measure() as calls:
        finish_measured(site, job, prompt, base_release, draft_base, edit, files, asked, calls)


def finish_measured(site, job, prompt, base_release, draft_base, edit, files, asked, calls):
    def stopped():
        with db(read_only=True) as c:
            if not execution_active(c):
                return True
            result = current(c, site, job)
            if result["status"] != "running":
                return True
            if not blocked(c, site, "ai"):
                return False
        # A job accepted before the block must not start another model call.
        with db() as c:
            if not execution_active(c):
                return True
            result = current(c, site, job)
            if result["status"] == "running" and blocked(c, site, "ai"):
                result = dict(jobId=job, status="failed", errorCode="CANCELLED")
                put(c, site, "job", job, result)
                credits.settle(c, site, job, False)
            return result["status"] != "running"

    asks, notices, wants_form = [], [], False
    try:
        time.sleep(float(os.getenv("GRIGO_DELAY", "2")))
        # Do not pay for a model call whose result would be discarded.
        if stopped():
            with db() as c:
                # Only enrich an existing refund. A replacement worker owns pending credit.
                entry = get(c, site, "credit-job", job) or {}
                if entry.get("saved") is False:
                    credits.settle(c, site, job, False, calls)
            return
        if os.getenv("GRIGO_ROLE") == "be1":
            if (edit["request"] if edit else prompt) == "mock:fail":
                raise ValueError()
            raw = edit["spec"] if edit else A["spec"]
            reason = "BE1 단독 모드에서는 페이지를 고치지 않습니다." if edit else None
        elif edit:
            from workers.ai.provider import usage_task

            if edit["spec"]["schemaVersion"] == 2:
                from workers.ai.sections.edit import edit as edit_page
            else:
                from workers.ai.edit import edit as edit_page

            with usage_task(job, site):
                edited = edit_page(**edit, prompt=prompt, stopped=stopped, files=files)
            raw, reason = edited["spec"], edited["reason"]
            wants_form = edited.get("form", False)
        else:
            from workers.ai.provider import LIVE, generate, usage_task
            from workers.ai.questions import questions

            # Pages made of components. Without it, the text blocks of schemaVersion 1.
            if os.getenv("GRIGO_SECTIONS") == "1":
                from workers.ai.sections.generate import generate as generate_sections

                with usage_task(job, site):
                    made = generate_sections(prompt, stopped=stopped, rng=random.Random(job), files=files)
                raw, reason = made["spec"], made["reason"]
                notices = checked_notes(made.get("notes", []))
            else:
                with usage_task(job, site):
                    raw, reason = generate(prompt, stopped=stopped, files=files), None
                raw = dict(raw)
                notices = checked_notes(raw.pop("notes", []))
            # The mock page is a fixed example, so nothing is missing from it.
            if os.getenv("GRIGO_AI_MODE") in LIVE and not asked:
                # Code is left out: its 1/2 would read as a date.
                texts = [text for name, text in files if name.lower().endswith((".txt", ".md"))]
                asks = questions("\n".join([prompt, *texts]))
        if edit and edit["spec"].get("links"):
            raw = {**raw, "links": edit["spec"]["links"]}
        spec = PAGE.validate_python(raw).model_dump(exclude_none=True)
        guard_write(spec)
        require_available(spec)
        result = dict(jobId=job, status="succeeded", spec=spec, revision=1)
        # A prompt, title or attachment cannot authorize a private upload.
        if section_images.selected(spec) - section_images.selected(edit["spec"] if edit else {}):
            raise InvalidOutput("unselected upload")
        if reason:
            result["reason"] = reason
        if wants_form:
            result["form"] = True
        if asks:
            result["questions"] = asks
    except HTTPException as error:
        if _database_busy(error):
            logging.getLogger(__name__).warning("job paused on temporary database contention: %s", job)
            return
        # Keep the job contract closed. Never expose unrelated HTTP details.
        code = "GENERATION_FAILED"
        if error.detail in ("STOCK_PHOTO_UNAVAILABLE", "STOCK_PHOTO_CHECK_FAILED"):
            code = error.detail
        result = dict(jobId=job, status="failed", errorCode=code)
    except (ValidationError, InvalidOutput):
        result = dict(jobId=job, status="failed", errorCode="INVALID_OUTPUT")
    except NotPageRequest:
        result = dict(jobId=job, status="failed", errorCode="NOT_PAGE_REQUEST")
    except GenerationTimeout:
        result = dict(jobId=job, status="failed", errorCode="GENERATION_TIMEOUT")
    except Exception:
        result = dict(jobId=job, status="failed", errorCode="GENERATION_FAILED")
    for attempt in range(3):
        try:
            with db() as c:
                if not execution_active(c):
                    return
                # Late results must not replace a job that timed out or was cancelled.
                if current(c, site, job)["status"] != "running":
                    credits.settle(c, site, job, False, calls)
                    return
                put(c, site, "job", job, {**result, "baseRelease": base_release})
                discard_input(c, site, job)
                if result["status"] == "succeeded" and notices:
                    meta = get(c, site, "job-meta", job) or {}
                    put(c, site, "job-meta", job, {**meta, "notes": [note.model_dump() for note in notices]})
                changed = result["status"] == "succeeded" and (
                    edit is None or result["spec"] != edit["spec"]
                )
                credits.settle(c, site, job, changed, calls)
                active = get(c, site, "active", "current")
                # After another publish this result can no longer be published or saved.
                # A draft saved while the job ran is newer, so it stays (#103).
                if (
                    result["status"] == "succeeded"
                    and base_release == (active["releaseId"] if active else None)
                    and draft_base == draft_version(c, site)
                ):
                    save_draft(c, site, job, result["spec"])
            return
        except HTTPException as error:
            if not _database_busy(error):
                raise
            if attempt == 2:
                logging.getLogger(__name__).warning("job completion deferred on DATABASE_BUSY: %s", job)
                return
            time.sleep(0.5)


async def wait(job):
    """The request awaits its job, so a stopping server still waits for it."""
    await asyncio.shield(asyncio.wrap_future(job))


@contextmanager
def asking(site, counter, caller):
    """Hold one of the few places for a short AI answer that the request itself waits for."""
    with ASKING_LOCK:
        with db() as c:
            sites = quota_sites(c, site, caller)
            if len(ASKING) >= QUESTIONS or sum(active in sites for active in ASKING) >= SITE_JOBS:
                raise HTTPException(429, "Too many running questions")
            action = "generate" if counter == "-questions" else "recommend"
            if not credits.can_assist(c, site, caller, action):
                raise HTTPException(429, "Trial credits exhausted")
            # Counted apart across the same sites, so asking never uses up the pages left for today.
            consume_generation(c, site, counter, sites=sites)
        ASKING.append(site)
    try:
        yield
    finally:
        with ASKING_LOCK:
            ASKING.remove(site)


@router.post(
    "/questions", response_model=Asked, response_model_exclude_none=True
)
def ask_first(siteId: str, body: Prompt, caller: Caller):
    """What to ask before a page is made. Nothing is stored.

    On any error the caller can go straight to POST /generations.
    """
    if siteId == B["siteId"]:
        raise HTTPException(403)
    if os.getenv("GRIGO_ROLE") == "be1":
        return dict(questions=[])
    from workers.ai.provider import LIVE, usage_task
    from workers.ai.questions import ask_first as ask

    # The mock page is a fixed example, so answers would change nothing.
    if os.getenv("GRIGO_AI_MODE") not in LIVE:
        return dict(questions=[])
    try:
        with asking(siteId, "-questions", caller), usage_task(site_id=siteId):
            return dict(questions=ask(body.prompt))
    except NotPageRequest:
        return dict(questions=[], errorCode="NOT_PAGE_REQUEST")
    except HTTPException:
        raise
    except Exception:
        # The provider already logged why, without the prompt.
        raise HTTPException(502, "Questions are unavailable") from None


@router.post("/generations", status_code=202, response_model=Running)
def generate(
    siteId: str,
    body: Generate,
    background: BackgroundTasks,
    caller: Caller,
    idempotency_key: str = Header(min_length=1),
):
    if siteId == B["siteId"]:
        raise HTTPException(403)

    def create(job):
        draft_base = draft_version(c, siteId, body.version)
        files = attached(c, siteId, body.fileIds or [])
        if os.getenv("GRIGO_SECTIONS") == "1":
            require_receipt()
        sites = quota_sites(c, siteId, caller)
        claim(c, siteId, job, sites)
        credits.reserve(c, siteId, job, "generate", caller=caller)
        consume_generation(c, siteId, sites=sites)
        result = dict(jobId=job, status="running")
        put(c, siteId, "job", job, dict(result, startedAt=time.time()))
        # Edits need the first request. Kept apart: job rows are API responses.
        put(c, siteId, "job-prompt", job, body.prompt)
        put(c, siteId, "job-meta", job, dict(type="generate", createdAt=time.time()))
        generation_accepted(c, caller)
        active = get(c, siteId, "active", "current")
        base_release = active["releaseId"] if active else None
        start(siteId, job, body.prompt, base_release, draft_base, None, files, body.asked)
        return result

    with accepting(background) as (c, start):
        # Preserve the idempotency digest of clients predating fileIds and asked.
        fields = body.model_dump(exclude_defaults=True)
        return once(c, siteId, "job", idempotency_key, fields, create)


@router.post("/generations/{jobId}/edits", status_code=202, response_model=Running)
def edit(
    siteId: str,
    jobId: str,
    body: Edit,
    background: BackgroundTasks,
    caller: Caller,
    idempotency_key: str = Header(min_length=1),
):
    """Edit the owner's draft from a request in words. The result is a new job."""
    if siteId == B["siteId"]:
        raise HTTPException(403)
    page = body.spec.model_dump(exclude_none=True)
    guard_write(page)

    def create(new):
        source = current(c, siteId, jobId)
        if not source:
            raise HTTPException(404)
        active = get(c, siteId, "active", "current")
        base_release = active["releaseId"] if active else None
        if (
            source["status"] != "succeeded"
            or body.revision != source["revision"]
            or (body.baseRelease or source.get("baseRelease")) != base_release
        ):
            raise HTTPException(409, "invalid job or revision")
        # Publication conflicts must use the publication-choice flow.
        # Check the draft version before claiming a slot or charging usage.
        draft_base = draft_version(c, siteId, body.version)
        if not section_images.editable(c, siteId, source["spec"], page):
            raise HTTPException(422, "unexpected edit")
        if body.selected and body.selected not in {b["id"] for b in page["blocks"]}:
            raise HTTPException(422, "unknown selected block")
        if page["schemaVersion"] == 2 and needs_migration(page["blocks"]):
            raise HTTPException(409, "RETIRED_SECTION_MIGRATION_REQUIRED")
        # A draft may predate the stock-photo review. Let the owner replace
        # a withheld image. A missing receipt instead needs an operator fix:
        # stop before the job consumes quota or sends anything to the model.
        check_photo_edit(page, body.request, body.selected)
        files = attached(c, siteId, body.fileIds or [])
        sites = quota_sites(c, siteId, caller)
        claim(c, siteId, new, sites)
        credits.reserve(c, siteId, new, "edit", caller=caller)
        consume_generation(c, siteId, sites=sites)
        result = dict(jobId=new, status="running")
        put(c, siteId, "job", new, dict(result, startedAt=time.time()))
        # Drafts saved before this API have no prompt.
        prompt = get(c, siteId, "job-prompt", jobId) or ""
        put(c, siteId, "job-prompt", new, prompt)
        meta = dict(type="edit", createdAt=time.time())
        if needed := marketplace.required_modules(c, siteId, jobId):
            meta["modules"] = needed
        put(c, siteId, "job-meta", new, meta)
        change = dict(spec=page, request=body.request, selected=body.selected)
        start(siteId, new, prompt, base_release, draft_base, change, files)
        return result

    with accepting(background) as (c, start):
        # Preserve the idempotency digest of clients predating baseRelease.
        fields = body.model_dump()
        if body.baseRelease is None:
            fields.pop("baseRelease")
        if body.fileIds is None:
            fields.pop("fileIds")
        if body.version is None:
            fields.pop("version")
        key_body = {"jobId": jobId, **fields}
        return once(c, siteId, "job", idempotency_key, key_body, create)


@router.get(
    "/generations/{jobId}",
    response_model=Running | Done | Failed,
    response_model_exclude_none=True,
)
def status(siteId: str, jobId: str):
    with db() as c:
        job = current(c, siteId, jobId)
        if job and job["status"] == "succeeded":
            generation = get(c, siteId, "release-generation", "current")
            latest = (
                get(c, siteId, "release-history", str(generation))
                if generation
                else None
            )
            if latest and latest.get("restoredFrom") and latest["releaseId"] != job.get("baseRelease"):
                # A restore has no generation job to offer as the current public page.
                job["restoredBase"] = latest["releaseId"]
            if get(c, siteId, "restore-revision", jobId) == job["revision"]:
                job["restoredRevision"] = job["revision"]
            if (
                latest
                and latest.get("jobId")
                and latest["jobId"] != jobId
                and latest["releaseId"] != job.get("baseRelease")
            ):
                # Only this response carries the conflict. Never advance the stored base on read.
                job["conflict"] = {
                    "jobId": latest["jobId"],
                    "releaseId": latest["releaseId"],
                }
        return view(c, siteId, job)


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
            credits.settle(c, siteId, jobId, False)
            discard_input(c, siteId, jobId)
        return view(c, siteId, job)


class DraftFields(Strict):
    jobId: str
    revision: int = Field(ge=1)
    spec: Page
    # The number this screen last received, or 0 when the site has no draft.
    version: int = Field(ge=0)


class DraftSave(DraftFields):
    baseRelease: str | None = Field(default=None, min_length=1)


class Draft(DraftSave):
    savedAt: datetime


@router.get("/draft", response_model=Draft, response_model_exclude_none=True)
def draft(siteId: str):
    """The site's draft, with the revision to publish it with now."""
    if siteId == B["siteId"]:
        raise HTTPException(403)
    with db() as c:
        saved = saved_draft(c, siteId)
        if not saved:
            raise HTTPException(404)
        return saved


@router.get("/modules", response_model=list[marketplace.ModuleState])
def modules(siteId: str):
    """What the draft's template needs before publishing. Empty for a page without such a template."""
    with db() as c:
        saved = saved_draft(c, siteId)
        if not saved:
            return []
        needed = marketplace.required_modules(c, siteId, saved["jobId"])
        return marketplace.module_states(needed, saved["spec"], c, siteId)


@router.post("/draft", response_model=Draft, response_model_exclude_none=True)
def update_draft(siteId: str, body: DraftSave):
    """Save edits made on the screen. Sending the same content again is safe."""
    if siteId == B["siteId"]:
        raise HTTPException(403)
    page = body.spec.model_dump(exclude_none=True)
    guard_write(page)
    with db() as c:
        source = current(c, siteId, body.jobId)
        if not source:
            raise HTTPException(404)
        active = get(c, siteId, "active", "current")
        if (
            source["status"] != "succeeded"
            or body.revision != source["revision"]
            or (body.baseRelease or source.get("baseRelease"))
            != (active["releaseId"] if active else None)
        ):
            raise HTTPException(409, "invalid job or revision")
        return {
            **save_draft(c, siteId, body.jobId, page, submitted=body, original=source["spec"]),
            "revision": source["revision"],
        }


@router.get("/collect", response_model=Collect)
def collect(siteId: str):
    with db() as c:
        return {"collect": collecting(c, siteId)}


@router.post(
    "/collect",
    response_model=Collect,
    responses={501: {"description": "Collection unavailable in split DB test mode"}},
)
def update_collect(siteId: str, body: Collect):
    """Turn visit collection on or off at once. Events already stored are kept."""
    if split():
        raise HTTPException(501, "Collection is unavailable in split DB test mode")
    with db() as c:
        set_collecting(c, siteId, body.collect)
        return body


@router.get("/journey")
def period(siteId: str, base: str, days: Literal["1","7","30"], yesterday: bool=False):
    if yesterday and days!="1":
        raise HTTPException(422,"invalid period")
    with visit_store() as c:
        page=live_page(c,siteId)
        if not page or page["releaseId"]!=base:
            raise HTTPException(409,"refresh report")
        day = datetime.now(KST).date() - timedelta(days=int(yesterday))
        eligible = can_advise(week_visitors(c, siteId, day))
    result = journey(None, siteId, day.isoformat(), page, int(days), eligible=eligible)
    if result and page["spec"].get("form") and not split():
        result["receivedCount"] = forms.received_count(siteId, base, result["start"], result["end"])
    with db(read_only=True) as c:
        if (live_page(c, siteId) or {}).get("releaseId") != base:
            raise HTTPException(409, "refresh report")
    if result and yesterday:
        result.update(move=None, comparison=None)
    return result


@router.get("/report", response_model=Report, response_model_exclude_none=True)
def report(siteId: str, caller: Caller):
    if siteId != B["siteId"]:
        with visit_store() as c:
            result = visit_report(c, siteId)
            page = live_page(c, siteId)
        if not result:
            raise HTTPException(404, "no public page")
        if page["spec"].get("form") and not split():
            result["journey"]["receivedCount"] = forms.received_count(
                siteId, result["baseRelease"], result["asOf"], result["asOf"]
            )
        if result.get("journey", {}) and result["journey"]["visits"]:
            result["journey"]["summary"] = summarize(siteId, result, caller)
        return result
    with db() as c:
        base = comparison_base(c)
    return dict(
        synthetic=True,
        baseRelease=base,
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


@router.get("/report/detail", response_model=ReportDetail, response_model_exclude_none=True)
def report_detail(siteId: str, days: int = 7):
    if days not in (7, 30):
        raise HTTPException(422, "days must be 7 or 30")
    with visit_store() as c:
        result = visit_detail(c, siteId, days)
    if not result:
        raise HTTPException(404, "no public page")
    return result


@router.get(
    "/reports/{reportId}/proposal",
    response_model=Proposal,
    response_model_exclude_none=True,
)
def proposal(siteId: str, reportId: str, caller: Caller, base: str | None = None):
    if siteId != B["siteId"] and reportId == f"visits-{siteId}":
        with visit_store() as c:
            report = visit_report(c, siteId)
            path = (report or {}).get("journey")
            if not path or not path["move"] or report["baseRelease"] != base:
                raise HTTPException(409, "refresh report")
            current_page = get(c, siteId, "active", "current")["spec"]
            blocks = list(current_page["blocks"])
            index = next(i for i, b in enumerate(blocks) if b["id"] == path["move"])
            blocks.insert(move_target(current_page), blocks.pop(index))
            candidate = {**current_page, "blocks": blocks}
            if not within_edits(current_page,candidate):
                raise HTTPException(409,"invalid move")
            digest = spec_hash(candidate)
            target = next(s for s in path["steps"] if s["id"] == path["move"] and s["action"] == "click")
            offer = dict(
                prepared=True,
                proposalId="reach-" + digest[:16],
                candidateHash=digest,
                current=current_page,
                candidate=candidate,
                baseRelease=base,
                title="버튼을 첫 내용 바로 아래로 옮겨 보세요",
                reason=f"{report['asOf']} 방문 {path['visits']}회 중 " + click_line("버튼", target["seen"], target["clicked"]),
                about="버튼을 위로 옮기면 더 많은 방문자가 볼 수 있어요.",
            )
            put(c, siteId, "reach-offer", base, {**offer,"block":path["move"]})
            return offer
    if (siteId, reportId) != (B["siteId"], B["reportId"]):
        raise HTTPException(404)
    from workers.ai.provider import LIVE

    with db() as c:
        pages = proposal_pages(c)
        ready = dict(
            prepared=True,
            candidateHash=spec_hash(pages["candidate"]),
            **{k: pages[k] for k in ("proposalId", "current", "candidate")},
        )
        if os.getenv("GRIGO_AI_MODE") not in LIVE or pages["current"] != B["current"]:
            return shown(c, siteId, reportId, ready) or ready
    mine = Future()
    first = PROPOSING.setdefault(reportId, mine)
    if first is not mine:
        # Also shares a failure: a second call would pass the response time limit.
        return first.result()
    try:
        mine.set_result(choose(siteId, reportId, ready, caller))
    except Exception as error:
        mine.set_exception(error)
    finally:
        del PROPOSING[reportId]
    return mine.result()


def comparison_base(c) -> str:
    """Studio labels a comparison by its base and the following release."""
    site = B["siteId"]
    if split():
        pending_request(c, site)
    active = get(c, site, "active", "current")
    if not active:
        return B["baseRelease"]
    if active["spec"] == proposal_pages(c)["current"]:
        return active["releaseId"]
    # Restoring a candidate creates a new release too. The restored request
    # points at a history entry, not at the original proposal's base.
    return f"v{current_generation(c, site) - 1}"


def shown(c, site: str, report_id: str, ready: dict) -> dict | None:
    """Prefer the live candidate even when model calls have been disabled."""
    ready["baseRelease"] = comparison_base(c)
    made = get(c, site, "proposal", report_id)
    active = get(c, site, "active", "current")
    if made and made["current"] == ready["current"] and (
        not active or active["spec"] in (ready["current"], made["candidate"])
    ):
        return {**made, "baseRelease": ready["baseRelease"]}
    # After restoring the baseline the prepared proposal can be reissued
    # without a new model call, even if the original analysis failed.
    if active:
        return ready
    return None


def choose(site: str, report_id: str, ready: dict, caller: Founder | None) -> dict:
    job = uuid4().hex
    try:
        with db() as c:
            if found := shown(c, site, report_id, ready):
                return found
            credits.recover_recommendations(c, site)
            consume_generation(c, site, sites=quota_sites(c, site, caller))
            credits.reserve(c, site, job, "recommend", caller=caller)
    except HTTPException:
        # Roll back both the daily quota and the reservation before falling back.
        return ready
    try:
        with credits.measure() as calls:
            made = propose(ready)
    except Exception as error:
        with db() as c:
            credits.settle(c, site, job, False, calls)
        # The founder still gets the prepared page, and the next open tries again.
        logging.getLogger(__name__).warning("proposal failed: %s", type(error).__name__)
        return ready
    with db() as c:
        # Another tab may have applied the prepared page while the AI worked.
        if found := shown(c, site, report_id, ready):
            credits.settle(c, site, job, False, calls)
            return found
        credits.recover_recommendations(c, site)
        if job not in credits.pending_recommendations(c, site):
            # A timeout already refunded this call. Keep late usage only.
            credits.settle(c, site, job, False, calls)
            return ready
        put(c, site, "proposal", report_id, made)
        credits.settle(c, site, job, True, calls)
    return {**made, "baseRelease": ready["baseRelease"]}


def propose(ready: dict) -> dict:
    """Ask the AI for one change and return it as a proposal, ready to store."""
    from workers.ai.analyze import analyze
    from workers.ai.provider import usage_task

    with usage_task(site_id=B["siteId"]):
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
