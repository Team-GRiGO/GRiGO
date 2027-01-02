import json
import logging
import os
import threading
import time
from datetime import UTC, datetime, timedelta, timezone
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from pydantic import Field, model_validator
from sites import (
    AdditionalPage,
    Pages,
    check_version,
    checked_pages,
    current_pages,
    store_pages,
)
from sites import router as sites

from packages.visits import visit_report
from packages import domains, marketplace, page_links, section_images
from packages.incidents import queue_check, settle
from packages.local import blocked, db, get, once, owner, publication_db, put
from packages.sitespec import (
    ROOT,
    A,
    B,
    ExistingPage,
    Page,
    Strict,
    has_unknown_feature,
    release_hash,
    spec_hash,
)
from packages.stock_photos import require_available, require_publishable

site_releases = APIRouter(prefix="/v1/sites/{siteId}", dependencies=[Depends(owner)])
RELEASE_TTL = 30
LOCAL_PUBLISHER = uuid4().hex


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


class AddressRequest(Strict):
    slug: str | None = None


class Edited(AddressRequest):
    pagesVersion: int | None = Field(default=None, ge=0)
    pages: list[AdditionalPage] | None = None

    @model_validator(mode="after")
    def validate_paths(self):
        if self.pages is not None:
            Pages(pages=self.pages)
        return self

    baseRelease: str | None = Field(default=None, min_length=1)
    jobId: str
    revision: int = Field(ge=1)
    spec: Page


class Approved(Strict):
    proposalId: str
    candidateHash: str
    baseRelease: str


class DraftReference(Strict):
    jobId: str = Field(min_length=1)
    revision: int = Field(strict=True, ge=1)
    version: int = Field(strict=True, ge=1)


class Restore(Strict):
    expectedGeneration: int = Field(strict=True, ge=1)
    targetGeneration: int = Field(strict=True, ge=1)
    targetHash: str = Field(pattern="^[0-9a-f]{64}$")
    draft: DraftReference | None = None


class HistoryEntry(Strict):
    generation: int
    releaseId: str
    specHash: str
    mainSpecHash: str | None = None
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
    pages=None,
):
    entry = HistoryEntry(
        generation=generation,
        releaseId=version,
        specHash=release_hash(spec, pages),
        **({"mainSpecHash": spec_hash(spec)} if pages else {}),
        requestId=request_id,
        restoredFrom=restored_from,
        jobId=job_id,
    )
    # Older history readers omit only "spec" and reject unknown keys. Keep
    # single-page entries readable after rolling back to a pre-multipage build.
    stored = {**entry.model_dump(exclude_unset=True), "spec": spec}
    if pages:
        stored["pages"] = pages
    # INSERT only: never replace an earlier generation, even on a retry.
    conn.execute(
        "INSERT INTO records(site,kind,id,data) VALUES (?, 'release-history', ?, ?)",
        (site, str(generation), json.dumps(stored)),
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
            return {"proposalId": "legacy-b-01", "current": legacy["v1"], "candidate": legacy["v2"]}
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


@site_releases.get("/releases", response_model=list[HistoryEntry], response_model_exclude_unset=True)
def history(siteId: str):
    # May adopt a legacy generation or acknowledge split delivery.
    with db() as conn:
        if os.getenv("GRIGO_SPLIT_DB_TEST") == "1":
            pending_request(conn, siteId)
        current_generation(conn, siteId)
        rows = conn.execute(
            "SELECT data FROM records WHERE site=? AND kind='release-history' "
            "ORDER BY CAST(id AS INTEGER) DESC",
            (siteId,),
        )
        return [
            {k: v for k, v in json.loads(row[0]).items() if k not in {"spec", "pages"}} for row in rows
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


def reconcile(site):
    from packages.edge_recovery import recover

    recover(site, automatic=True)


def _static_form_version(conn, site, spec):
    from packages.forms import accepting, form_version

    form = spec.get("form") if isinstance(spec, dict) else None
    return form_version(form) if form and accepting(conn, site) else None


_FORMS_SYNC_GUARD = threading.Lock()
_FORMS_SYNC_LOCKS: dict[str, threading.Lock] = {}


def forms_sync_lock(site_id: str) -> threading.Lock:
    with _FORMS_SYNC_GUARD:
        return _FORMS_SYNC_LOCKS.setdefault(site_id, threading.Lock())


def _reconcile_static_forms(site, staged_release=None, staged_fv=None):
    """Sync the currently live release's static snapshot if forms changed mid-publish/reopen."""
    with forms_sync_lock(site):
        with publication_db() as conn:
            active = get(conn, site, "active", "current")
            if (
                not active
                or get(conn, site, "publication", "reopenUntil") is not None
                or get(conn, site, "edge-switch", "current")
                or pending_request(conn, site)
            ):
                return
            spec = active["spec"]
            slugs = domains.addresses(conn, site)
            pages = domains.published_pages(conn, site) if slugs else []
            pending_sync = bool(get(conn, site, "forms-static-sync", "pending"))
            if not slugs or not isinstance(spec, dict) or not spec.get("form"):
                if pending_sync:
                    put(conn, site, "forms-static-sync", "pending", None)
                return
            latest_fv = _static_form_version(conn, site, spec)
            needs_sync = pending_sync or (
                staged_release == active["releaseId"] and latest_fv != staged_fv
            )
            release_id = active["releaseId"]
            if needs_sync and not pending_sync:
                put(conn, site, "forms-static-sync", "pending", True)
        if not needs_sync:
            return
        from packages import publish_assets

        extra = {"form_version": latest_fv} if latest_fv else {}
        try:
            followup = publish_assets.stage(site, release_id, spec, pages, slugs, **extra)
            if followup is None:
                with publication_db() as conn:
                    put(conn, site, "forms-static-sync", "pending", None)
                return
            with publication_db() as conn:
                active = get(conn, site, "active", "current")
                if (
                    active
                    and active["releaseId"] == release_id
                    and domains.addresses(conn, site) == slugs
                    and _static_form_version(conn, site, spec) == latest_fv
                    and not pending_request(conn, site)
                    and not get(conn, site, "edge-switch", "current")
                ):
                    edge_switch(
                        conn,
                        site,
                        slugs,
                        "forms-reconcile",
                        lambda: publish_assets.switch(site, slugs, followup),
                    )
                    put(conn, site, "forms-static-sync", "pending", None)
        except (publish_assets.PublishError, HTTPException) as exc:
            logging.getLogger(__name__).warning(
                "Deferred static forms sync failed for %s: %s", site, exc
            )


def ensure_idle(conn, site):
    if get(conn, site, "edge-switch", "current"):
        raise HTTPException(409, "Edge switch in progress")


def edge_switch(conn, site, slugs, operation, send):
    # Reserve the site and aliases durably, then release the global writer lock.
    # A crash after CDN acknowledgement leaves a fence for reconciliation.
    ensure_idle(conn, site)
    from packages.publish_assets import reservation

    nonce = uuid4().hex
    put(conn, site, "edge-switch", "current", {
        "nonce": nonce,
        "operation": operation,
        "slugs": slugs,
        "started": time.time(),
        "stack": os.getenv("GRIGO_PUBLISH_STACK"),
    })
    for slug in slugs:
        put(conn, "studio", "edge-reservation", slug, site)
    raw = getattr(conn, "conn", conn)
    raw.commit()
    succeeded = False
    token = reservation.set(nonce)
    try:
        send()
        succeeded = True
    finally:
        reservation.reset(token)
        if raw is conn:
            conn.execute("BEGIN IMMEDIATE")
        elif os.getenv("GRIGO_STORAGE") == "rds":
            from packages.rds import reacquire_after_switch

            reacquire_after_switch(raw)
        else:
            raw.execute("SELECT pg_advisory_xact_lock(%s)", (0x475249474F,))
        journal = get(conn, site, "edge-switch", "current")
        if not succeeded and journal and "originals" in journal:
            # A timed-out conditional write may have reached CloudFront.
            # Keep its journal until an operator verifies the live pointer.
            raise HTTPException(503, "EDGE_RECOVERY_REQUIRED")
        marker = get(conn, site, "edge-switch", "current")
        if not marker or marker.get("nonce") != nonce:
            raise HTTPException(409, "Reservation changed")
        put(conn, site, "edge-switch", "current", None)
        for slug in slugs:
            put(conn, "studio", "edge-reservation", slug, None)
        if not succeeded:
            raw.commit()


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
            if not queued[0]:
                return request_id
            # The worker already switched the visitor copy. Record its receipt
            # even if the originating tab stopped polling. Never enqueue it again.
            snapshot = get(conn, site, "release-input", request_id)
            activate(conn, site, request_id, snapshot, delivered=True)
            return None
    snapshot = get(conn, site, "release-input", request_id)
    if get(conn, site, "edge-switch", "current"):
        return request_id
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


class PublicationDetails(Publication):
    latestRequestId: str | None = None


@site_releases.get("/publication", response_model=PublicationDetails, response_model_exclude_unset=True)
def publication(siteId: str, includeRequest: bool = False):
    with db(read_only=True) as conn:
        state = publication_state(conn, siteId)
        if not includeRequest:
            return state.model_dump()
        # The last accepted request stays here even after it finishes or fails.
        return PublicationDetails(
            **state.model_dump(),
            latestRequestId=get(conn, siteId, "release-pending", "current"),
        )


def go_live(conn, site):
    """Open the same generation again and have it checked like a new one."""
    # While it still counts as closed, so that reopening cannot revive an old approval.
    settle(conn)
    put(conn, site, "publication", "reopenUntil", None)
    generation = current_generation(conn, site)
    entry = get(conn, site, "release-history", str(generation))
    if entry:
        queue_check(conn, site, generation, entry["releaseId"], entry["specHash"])


def change_visibility(site, key, action, slug=None):
    if site == B["siteId"]:
        raise HTTPException(403, "visibility changes unavailable for founder-b")

    # Split delivery only carries releases. A control-only change would leave
    # the visitor copy and queued deliveries untouched. Reject before once().
    if os.getenv("GRIGO_SPLIT_DB_TEST") == "1":
        raise HTTPException(501, "Visibility changes are unavailable in split DB test mode")

    reconcile(site)
    payload = {"action": action}
    if slug is not None:
        payload["slug"] = slug

    def check_reopen(conn, state):
        if state.reopenUntil is None or time.time() >= state.reopenUntil.timestamp():
            raise HTTPException(409, "publish required")
        active = get(conn, site, "active", "current")
        if active:
            section_images.require_uploads(conn, site, active["spec"], domains.published_pages(conn, site))
        if pending_request(conn, site):
            raise HTTPException(409, "release in progress")
        existing = get(conn, site, "active", "current")
        if existing:
            home = existing["spec"]
            pages = page_links.prepare(
                conn, site, home, domains.published_pages(conn, site), restore=True, recovery=True, reopening=True,
            )
            require_publishable(home, page_links.visible_pages(home, pages))
        return domains.requested(conn, site, slug)

    def change(_):
        ensure_idle(conn, site)
        state = publication_state(conn, site)
        if action == "unpublish":
            # The same write lock guards finish_publish and its pending check.
            pending = pending_request(conn, site)
            if pending:
                fail(conn, site, pending, "PUBLISH_CANCELLED")
            if state.status == "live":
                slugs = domains.addresses(conn, site)
                if slugs:
                    from packages import publish_assets

                    try:
                        edge_switch(conn, site, slugs, action, lambda: publish_assets.withdraw(site, slugs))
                    except publish_assets.PublishError as exc:
                        raise HTTPException(503, "UNPUBLISH_FAILED") from exc
                put(conn, site, "publication", "reopenUntil", time.time() + 7 * 86400)
                settle(conn)
        elif state.status == "live":
            if slug and domains.addresses(conn, site)[:1] != [slug]:
                raise HTTPException(409, "Site is already live")
        else:
            check_reopen(conn, state)
            go_live(conn, site)
        return publication_state(conn, site).model_dump(mode="json")

    with publication_db() as conn:
        # Return completed retries before doing any network I/O.
        if action == "unpublish" or get(conn, site, "publication-key", key):
            return once(conn, site, "publication", key, payload, change)
        closed = publication_state(conn, site)
        if closed.status == "live":
            return once(conn, site, "publication", key, payload, change)
        slugs = check_reopen(conn, closed)
        if not slugs:
            return once(conn, site, "publication", key, payload, change)
        generation = current_generation(conn, site)
        active = get(conn, site, "active", "current")
        pages = domains.published_pages(conn, site)
        fv = _static_form_version(conn, site, active["spec"])

    from packages import publish_assets

    try:
        extra = {"form_version": fv} if fv else {}
        staged = publish_assets.stage(
            site, active["releaseId"], active["spec"], pages, slugs, **extra
        )
    except publish_assets.PublishError as exc:
        raise HTTPException(503, "REOPEN_FAILED") from exc

    def resume(_):
        ensure_idle(conn, site)
        state = publication_state(conn, site)
        if state != closed or current_generation(conn, site) != generation:
            raise HTTPException(409, "Publication changed during reopen")
        if check_reopen(conn, state) != slugs:
            raise HTTPException(409, "Addresses changed during reopen")
        if _static_form_version(conn, site, active["spec"]) != fv:
            raise HTTPException(409, "Forms changed during reopen")
        try:
            edge_switch(conn, site, slugs, action, lambda: publish_assets.switch(site, slugs, staged))
        except publish_assets.PublishError as exc:
            raise HTTPException(503, "REOPEN_FAILED") from exc
        domains.bind(conn, site, slugs)
        go_live(conn, site)
        return publication_state(conn, site).model_dump(mode="json")

    # A competing request may have consumed the same key while we staged.
    with publication_db() as conn:
        result = once(conn, site, "publication", key, payload, resume)
    _reconcile_static_forms(site, active["releaseId"], fv)
    return result


VISIBILITY_ERRORS = {501: {"description": "Visibility changes unavailable in split DB test mode"}}


@site_releases.post("/unpublish", response_model=Publication, responses=VISIBILITY_ERRORS)
def unpublish(siteId: str, idempotency_key: str = Header(min_length=1)):
    return change_visibility(siteId, idempotency_key, "unpublish")


@site_releases.post(
    "/reopen",
    response_model=Publication,
    responses={409: {"description": "Publish required or pending"}, **VISIBILITY_ERRORS},
)
def reopen(siteId: str, idempotency_key: str = Header(min_length=1), body: AddressRequest | None = None):
    return change_visibility(siteId, idempotency_key, "reopen", body.slug if body else None)


def save_draft(c, site, job, spec):
    """Replace the site's only draft. The same content keeps its version."""
    draft = get(c, site, "draft", "current") or dict(version=0)
    if (draft.get("jobId"), draft.get("spec")) != (job, spec):
        now = datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds")
        draft = dict(jobId=job, spec=spec, version=draft["version"] + 1, savedAt=now)
        put(c, site, "draft", "current", draft)
    return draft


def publish_improvement(conn, site, version, spec, generation):
    # Give the approved page its own editable job. Older tabs can resolve conflicts
    # via the same release history as two independent drafts.
    previous = get(conn, site, "release-history", str(generation)) or {}
    draft = get(conn, site, "draft", "current")
    current = get(conn, site, "active", "current")
    follows_live = not draft or draft["spec"] == current["spec"]
    source = previous.get("jobId") or (draft["jobId"] if draft and follows_live else None)
    if source:
        prompt = get(conn, site, "job-prompt", source)
        if prompt:
            put(conn, site, "job-prompt", version, prompt)
    put(conn, site, "job", version, dict(
        jobId=version, status="succeeded", spec=spec, revision=1, baseRelease=version,
    ))
    if follows_live:
        save_draft(conn, site, version, spec)


def activate(conn, site, request_id, snapshot, staged=None, *, delivered=False):
    spec = snapshot["spec"]
    version = snapshot["releaseId"]
    pages = snapshot.get("pages", [])
    # A split-DB receipt only records the worker's completed public switch.
    # A newer photo policy must not prevent that history from catching up.
    if not delivered:
        require_publishable(spec, page_links.visible_pages(spec, pages))
    if release_hash(spec, pages) != snapshot["specHash"]:
        fail(conn, site, request_id, "HASH_MISMATCH")
        return
    section_images.require_uploads(conn, site, spec, pages)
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
    # Only the draft confirmed by this founder can continue from the new base.
    # A later save must keep its content and its own conflict checks.
    draft = snapshot["source"].get("draft")
    if draft:
        draft_job = confirmed_draft(conn, site, draft)
        if not draft_job:
            fail(conn, site, request_id, "STALE_BASE")
            return
    # A feature might have been closed since preflight. Do not switch the
    # live version or expose the staged data if any target stopped working.
    # A delivery receipt records a switch that has already happened. A later
    # closure must not leave the visitor and control copies disagreeing.
    if not delivered:
        try:
            page_links.prepare(conn, site, spec, pages, restore=True, recovery=bool(snapshot.get("incidentId")))
        except HTTPException:
            fail(conn, site, request_id, "LINK_TARGET_CHANGED")
            return
    # The address is checked again under the same writer lock as activation.
    # A competing publication can claim it between acceptance and activation.
    slug = snapshot["source"].get("slug")
    if slug and domains.unavailable(conn, site, slug):
        fail(conn, site, request_id, "DOMAIN_TAKEN")
        return
    slugs = domains.requested(conn, site, slug)
    if slugs:
        from packages import publish_assets

        edge_switch(conn, site, slugs, request_id, lambda: publish_assets.switch(site, slugs, staged))
    domains.bind(conn, site, slugs)
    put(conn, site, "published-pages", "current", pages)
    # Do not roll back a newer tab's edits when publishing an explicit page set.
    draft_pages = page_links.visible_pages(spec, pages)
    if snapshot.get("draftPagesHash") == spec_hash(current_pages(conn, site)) and draft_pages != current_pages(conn, site):
        store_pages(conn, site, draft_pages, published_home=spec)
    job_id = snapshot["source"].get("jobId")
    if (snapshot["source"].get("proposalId") or "").startswith("reach-"):
        publish_improvement(conn, site, version, spec, generation)
        job_id = version
    archive(
        conn,
        site,
        generation + 1,
        version,
        spec,
        request_id,
        snapshot["source"].get("targetGeneration"),
        job_id,
        pages,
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
    job = get(conn, site, "job", job_id) if job_id else None
    if draft:
        put(conn, site, "job", draft["jobId"], {
            **draft_job, "baseRelease": version, "revision": draft_job["revision"] + 1,
        })
        put(conn, site, "restore-revision", draft["jobId"], draft_job["revision"] + 1)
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
            "publicUrl": domains.url(slugs[0]) if slugs else public_url(site),
        },
    )


def finish_publish(site, request_id):
    try:
        time.sleep(float(os.getenv("GRIGO_PUBLISH_DELAY", "0.3")))
        with publication_db() as conn:
            if pending_request(conn, site) != request_id:
                return
            if blocked(conn, site, "publish"):
                fail(conn, site, request_id, "PUBLISH_CANCELLED")
                return
            snapshot = get(conn, site, "release-input", request_id)
            slugs = domains.requested(conn, site, snapshot["source"].get("slug"))
            if slugs:
                section_images.require_uploads(conn, site, snapshot["spec"], snapshot.get("pages", []))
            if not slugs:
                activate(conn, site, request_id, snapshot)
                return
            require_available(snapshot["spec"], snapshot.get("pages", []))
            fv = _static_form_version(conn, site, snapshot["spec"])

        # Upload and validate the immutable generation outside SQLite's writer
        # lock. Readers continue to see the previous release while staging.
        from packages import publish_assets

        pages = snapshot.get("pages", [])
        if release_hash(snapshot["spec"], pages) != snapshot["specHash"]:
            with publication_db() as conn:
                if pending_request(conn, site) == request_id:
                    fail(conn, site, request_id, "HASH_MISMATCH")
            return
        extra = {"form_version": fv} if fv else {}
        staged = publish_assets.stage(
            site, snapshot["releaseId"], snapshot["spec"], pages, slugs, **extra
        )
        committed_fv = fv
        with publication_db() as conn:
            if pending_request(conn, site) != request_id:
                return
            if blocked(conn, site, "publish"):
                fail(conn, site, request_id, "PUBLISH_CANCELLED")
                return
            latest_fv = _static_form_version(conn, site, snapshot["spec"])
            if latest_fv == fv:
                activate(conn, site, request_id, snapshot, staged)
                committed_fv = fv
            else:
                committed_fv = None
        if committed_fv is None:
            # Forms switch changed while staging; re-stage once with the latest state.
            extra = {"form_version": latest_fv} if latest_fv else {}
            staged = publish_assets.stage(
                site, snapshot["releaseId"], snapshot["spec"], pages, slugs, **extra
            )
            with publication_db() as conn:
                if pending_request(conn, site) != request_id:
                    return
                if blocked(conn, site, "publish"):
                    fail(conn, site, request_id, "PUBLISH_CANCELLED")
                    return
                if _static_form_version(conn, site, snapshot["spec"]) != latest_fv:
                    fail(conn, site, request_id, "PUBLISH_FAILED")
                    return
                activate(conn, site, request_id, snapshot, staged)
                committed_fv = latest_fv
        _reconcile_static_forms(site, snapshot["releaseId"], committed_fv)
    except Exception as exc:  # noqa: BLE001 - background task boundary, record unexpected failures too
        logging.getLogger(__name__).error(
            "PUBLISH_FAILED request_id=%s error_type=%s", request_id, type(exc).__name__
        )
        # The activation transaction has rolled back before marking the request failed.
        with publication_db() as conn:
            if not get(conn, site, "edge-switch", "current") and pending_request(conn, site) == request_id:
                taken = isinstance(exc, HTTPException) and exc.detail == "DOMAIN_TAKEN"
                fail(conn, site, request_id, "DOMAIN_TAKEN" if taken else "PUBLISH_FAILED")
        _reconcile_static_forms(site)


def publish_base(conn, site):
    """The release and generation a new release replaces, when one may start now."""
    ensure_idle(conn, site)
    public_url(site)
    if blocked(conn, site, "publish"):
        raise HTTPException(503, "Publishing is paused by operators")
    if pending_request(conn, site):
        raise HTTPException(409, "release in progress")
    return active_version(conn, site), current_generation(conn, site)


def verified_snapshot(conn, site, generation, expected_hash):
    target = get(conn, site, "release-history", str(generation))
    if not target:
        raise HTTPException(404, "unknown generation")
    if (
        target["specHash"] != expected_hash
        or release_hash(target["spec"], target.get("pages")) != expected_hash
    ):
        raise HTTPException(409, "restore hash mismatch")
    return target["spec"], target.get("pages", [])


class ReleasePreview(Pages):
    spec: Page | ExistingPage


@site_releases.get("/releases/{generation}/preview", response_model=ReleasePreview,
                   response_model_exclude_none=True)
def preview(siteId: str, generation: int, targetHash: str):
    """Read the approved snapshot without starting a release or changing the draft."""
    with db() as conn:
        spec, pages = verified_snapshot(conn, siteId, generation, targetHash)
        # Verify the immutable snapshot first. Only the Studio response expands the shared frame.
        return ReleasePreview(spec=spec, pages=page_links.visible_pages(spec, pages))


def confirmed_draft(conn, site, draft):
    saved = get(conn, site, "draft", "current")
    job = get(conn, site, "job", draft["jobId"])
    if (
        saved and saved["jobId"] == draft["jobId"]
        and saved["version"] == draft["version"]
        and job and job["status"] == "succeeded"
        and job["revision"] == draft["revision"]
    ):
        return job


def restore_page(conn, site, body: Restore, generation, request_id):
    """The stored page and additional pages to restore, and their new release ID."""
    if publication_state(conn, site).status != "live":
        raise HTTPException(409, "site is unpublished")
    if body.expectedGeneration != generation or body.targetGeneration >= generation:
        raise HTTPException(409, "stale generation or invalid target")
    if body.draft and not confirmed_draft(conn, site, body.draft.model_dump()):
        raise HTTPException(409, "draft changed elsewhere")
    spec, pages = verified_snapshot(conn, site, body.targetGeneration, body.targetHash)
    version = f"v{generation + 1}" if site == B["siteId"] else "a-" + request_id
    return spec, pages, version


def accept(conn, site, request_id, background, *, spec, pages, source, **fields):
    """Store an approved release and publish it after this transaction."""
    # Both owner and operator restores already checked the immutable target
    # generation and hash. Disabling new writes must not strand that history.
    restore = "targetGeneration" in source
    if not restore:
        page_links.guard_write(spec, pages)
    pages = page_links.prepare(
        conn, site, spec, pages, restore=restore, recovery=bool(fields.get("incidentId")),
    )
    require_publishable(spec, page_links.visible_pages(spec, pages))
    if os.getenv("GRIGO_SPLIT_DB_TEST") == "1" and (
        pages or source.get("slug") or domains.addresses(conn, site)
    ):
        raise HTTPException(501, "Split DB test delivery only supports single pages")
    section_images.require_uploads(conn, site, spec, pages)
    snapshot = {
        "spec": spec,
        "pages": pages,
        "specHash": release_hash(spec, pages),
        "createdAt": time.time(),
        "deadline": time.time() + (180 if os.getenv("GRIGO_PUBLISH_STACK") else RELEASE_TTL),
        "source": source,
        **fields,
    }
    result = {"requestId": request_id, "status": "pending"}
    put(conn, site, "release-input", request_id, snapshot)
    put(conn, site, "release", request_id, result)
    put(conn, site, "release-pending", "current", request_id)
    background.add_task(finish_publish, site, request_id)
    return result


def local_publication():
    """Only the single-store path has an in-process task with no external worker or edge."""
    return (
        os.getenv("GRIGO_STORAGE", "sqlite") == "sqlite"
        and not os.getenv("GRIGO_PUBLISH_STACK")
        and not os.getenv("GRIGO_PUBLISH_DIR")
        and not os.getenv("GRIGO_CONTROL_ORIGIN", "").startswith("https://")
    )


def retry_local_publication(conn, site, request_id, background):
    # Called only after owner and idempotency checks, inside the same writer
    # transaction. A restarted server may have lost the post-response task.
    if not local_publication() or get(conn, site, "release-pending", "current") != request_id:
        return
    snapshot = get(conn, site, "release-input", request_id)
    if not snapshot or snapshot.get("localPublisher") in (None, LOCAL_PUBLISHER):
        return
    if get(conn, site, "edge-switch", "current") or pending_request(conn, site) != request_id:
        return
    put(conn, site, "release-input", request_id, {**snapshot, "localPublisher": LOCAL_PUBLISHER})
    background.add_task(finish_publish, site, request_id)


@site_releases.post("/releases", status_code=202, response_model=Pending)
def publish(
    siteId: str,
    body: Edited | Approved | Restore,
    background: BackgroundTasks,
    idempotency_key: str = Header(min_length=1),
):
    reconcile(siteId)

    def create(request_id):
        base, generation = publish_base(c, siteId)
        extra_pages = []
        if isinstance(body, Restore):
            if body.draft and os.getenv("GRIGO_SPLIT_DB_TEST") == "1":
                raise HTTPException(501, "Draft-aware restore is unavailable in split DB test mode")
            spec, extra_pages, version = restore_page(c, siteId, body, generation, request_id)
        elif isinstance(body, Edited):
            if siteId == B["siteId"]:
                raise HTTPException(403)
            domains.requested(c, siteId, body.slug)
            if body.pages is not None:
                check_version(c, siteId, body.pagesVersion)
            extra_pages = (
                current_pages(c, siteId) if body.pages is None
                else checked_pages(
                    c, siteId, body.pages, keep=section_images.selected(body.spec.model_dump(exclude_none=True)),
                )
            )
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
            keep = section_images.selected(*(page["spec"] for page in extra_pages))
            if not section_images.editable(c, siteId, job["spec"], spec, keep=keep):
                raise HTTPException(422, "unexpected edit")
            if spec.get("siteName"):
                for page in extra_pages:
                    page["spec"]["siteName"] = spec["siteName"]
            # An apply button without a form is allowed: Studio tells the founder before publishing.
            if has_unknown_feature([spec["blocks"], *(page["spec"]["blocks"] for page in extra_pages)]):
                raise HTTPException(422, "UNKNOWN_FEATURE")
            # Restoring an earlier release skips this, as it skips the check above.
            needed = marketplace.required_modules(c, siteId, body.jobId)
            if any(m["state"] != "ready" for m in marketplace.module_states(needed, spec, c, siteId)):
                raise HTTPException(422, "MODULE_NOT_READY")
            version = "a-" + request_id
        elif siteId != B["siteId"] and body.proposalId.startswith("reach-"):
            offer = get(c,siteId,"reach-offer",base) if base else None
            if (not offer or body.baseRelease!=base or offer["proposalId"]!=body.proposalId
                    or body.candidateHash!=spec_hash(offer["candidate"])
                    or get(c,siteId,"publication","reopenUntil") is not None):
                raise HTTPException(409,"stale or unapproved proposal")
            report = visit_report(c, siteId)
            path = (report or {}).get("journey")
            if not path or path["move"] != offer["block"]:
                raise HTTPException(409, "refresh report")
            extra_pages = domains.published_pages(c, siteId)
            spec = offer["candidate"]
            version = "a-" + request_id
            put(c,siteId,"reach-baseline",version,{"release":base,"block":offer["block"]})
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
        metadata = (
            {"draftPagesHash": spec_hash(current_pages(c, siteId))}
            if isinstance(body, Edited) and body.pages is not None
            else {}
        )
        if local_publication():
            metadata["localPublisher"] = LOCAL_PUBLISHER
        return accept(
            c, siteId, request_id, background,
            spec=spec, pages=extra_pages, source=body.model_dump(exclude={"spec", "pages"}),
            baseRelease=base, baseGeneration=generation, releaseId=version, **metadata,
        )

    with publication_db() as c:
        fields = body.model_dump()
        if isinstance(body, Restore) and body.draft is None:
            fields.pop("draft")
        if isinstance(body, Edited):
            for field in ("baseRelease", "slug", "pages", "pagesVersion"):
                if fields[field] is None:
                    fields.pop(field)
        result = once(c, siteId, "release", idempotency_key, fields, create)
        retry_local_publication(c, siteId, result["requestId"], background)
        return result


@site_releases.get("/releases/{requestId}", response_model=Pending | Live | Failed)
def status(siteId: str, requestId: str):
    reconcile(siteId)
    # Checking a pending request can mark it expired.
    with db() as c:
        pending_request(c, siteId)
        result = get(c, siteId, "release", requestId)
        slugs = domains.addresses(c, siteId)
    if not result:
        raise HTTPException(404)
    if result["status"] == "live":
        result["publicUrl"] = domains.url(slugs[0]) if slugs else public_url(siteId)
    return result


# Both API entrypoints (standalone and EC2) mount the same combined router.
router = APIRouter()
router.include_router(sites)
router.include_router(site_releases)
