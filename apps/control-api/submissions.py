import logging
import os
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from jobs import Caller, asking
from pydantic import Field

from packages import domains, publish_assets
from packages.forms import accepting, checked, enabled, form_store, form_version, listing, mark, set_open
from packages.local import db, get, owner, publication_db, put
from packages.sitespec import B, FormConfig, Page, Strict
from packages.visits import live_page, split
from releases import _reconcile_static_forms, edge_switch, forms_sync_lock, pending_request, reconcile

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/sites/{siteId}", dependencies=[Depends(owner)])
SPLIT = {501: {"description": "Forms unavailable in split DB test mode"}}


class FormSwitch(Strict):
    open: bool


class FormRequest(Strict):
    request: str = Field(min_length=1, max_length=2000)
    # The page on the screen, with its form if it has one.
    spec: Page


class FormProposal(Strict):
    form: FormConfig | None = None
    # What the form cannot do, in the model's words.
    reason: str | None = None


class Trial(Strict):
    form: FormConfig
    answers: dict[str, str]
    consent: bool


class Tried(Strict):
    stored: Literal[False] = False


class Answer(Strict):
    id: str
    # As the visitor saw it, even after the founder changed the form.
    label: str
    type: str
    value: str


# done: the founder dealt with it. It can go back to received.
class Progress(Strict):
    status: Literal["received", "done"]


class Received(Strict):
    submissionId: str
    receivedAt: datetime
    releaseId: str
    status: Literal["received", "done"]
    answers: list[Answer]


class ReceivedList(Strict):
    items: list[Received]
    # Send it as before to get the older ones. Null on the last page.
    next: str | None


@router.get("/forms", response_model=FormSwitch)
def forms(siteId: str, background: BackgroundTasks):
    with db(read_only=True) as conn:
        is_open = accepting(conn, siteId)
        needs_sync = bool(get(conn, siteId, "forms-static-sync", "pending"))
    if needs_sync:
        background.add_task(_reconcile_static_forms, siteId)
    return {"open": is_open}


@router.post(
    "/forms",
    response_model=FormSwitch,
    responses={
        409: {"description": "Publication in progress or changed while updating forms"},
        503: {"description": "This server may not take submissions yet"},
        **SPLIT,
    },
)
def update_forms(siteId: str, body: FormSwitch):
    """Open or close the form at once. Closing stops intake in DB first even if CDN fails."""
    if split():
        raise HTTPException(501, "Forms are unavailable in split DB test mode")
    if body.open and not enabled():
        raise HTTPException(503, "Forms are not ready on this server")
    with forms_sync_lock(siteId):
        if not body.open:
            # Stop accepting submissions immediately in DB and durably mark static sync
            # pending until the edge snapshot is confirmed updated.
            with publication_db() as conn:
                set_open(conn, siteId, False)
                active = live_page(conn, siteId)
                slugs = domains.addresses(conn, siteId) if active else []
                pages = domains.published_pages(conn, siteId) if slugs else []
                form = active["spec"].get("form") if active else None
                if active and slugs and form:
                    put(conn, siteId, "forms-static-sync", "pending", True)
            reconcile(siteId)
            with publication_db() as conn:
                busy = bool(pending_request(conn, siteId) or get(conn, siteId, "edge-switch", "current"))
            if active and slugs and form and not busy:
                try:
                    staged = publish_assets.stage(
                        siteId, active["releaseId"], active["spec"], pages, slugs
                    )
                    if staged is not None:
                        with publication_db() as conn:
                            current_active = live_page(conn, siteId)
                            current_slugs = domains.addresses(conn, siteId) if current_active else []
                            if (
                                current_active
                                and current_active["releaseId"] == active["releaseId"]
                                and current_slugs == slugs
                                and not pending_request(conn, siteId)
                                and not accepting(conn, siteId)
                            ):
                                edge_switch(
                                    conn,
                                    siteId,
                                    slugs,
                                    "forms-close",
                                    lambda: publish_assets.switch(siteId, slugs, staged),
                                )
                                put(conn, siteId, "forms-static-sync", "pending", None)
                    else:
                        with publication_db() as conn:
                            put(conn, siteId, "forms-static-sync", "pending", None)
                except HTTPException as exc:
                    if exc.detail == "EDGE_RECOVERY_REQUIRED":
                        log.error("EDGE_RECOVERY_REQUIRED while closing forms for %s", siteId)
                        raise
                    log.warning("Static snapshot refresh skipped after closing forms for %s: %s", siteId, exc.detail)
                except publish_assets.PublishError as exc:
                    log.warning("Static snapshot refresh failed after closing forms for %s: %s", siteId, exc)
            return body

        reconcile(siteId)
        with publication_db() as conn:
            if pending_request(conn, siteId) or get(conn, siteId, "edge-switch", "current"):
                raise HTTPException(409, "Publication in progress")
            active = live_page(conn, siteId)
            slugs = domains.addresses(conn, siteId) if active else []
            pages = domains.published_pages(conn, siteId) if slugs else []
            form = active["spec"].get("form") if active else None
        staged = None
        if active and slugs and form:
            fv = form_version(form)
            try:
                staged = publish_assets.stage(
                    siteId, active["releaseId"], active["spec"], pages, slugs, form_version=fv
                )
            except publish_assets.PublishError as exc:
                raise HTTPException(503, "FORMS_PUBLISH_FAILED") from exc
        with publication_db() as conn:
            if pending_request(conn, siteId) or get(conn, siteId, "edge-switch", "current"):
                raise HTTPException(409, "Publication in progress")
            if staged is not None:
                current_active = live_page(conn, siteId)
                current_slugs = domains.addresses(conn, siteId) if current_active else []
                if (
                    not current_active
                    or current_active["releaseId"] != active["releaseId"]
                    or current_slugs != slugs
                ):
                    raise HTTPException(409, "Publication changed while updating forms")
                try:
                    edge_switch(
                        conn,
                        siteId,
                        slugs,
                        "forms-open",
                        lambda: publish_assets.switch(siteId, slugs, staged),
                    )
                except publish_assets.PublishError as exc:
                    raise HTTPException(503, "FORMS_PUBLISH_FAILED") from exc
            set_open(conn, siteId, True)
            put(conn, siteId, "forms-static-sync", "pending", None)
        return body


@router.post(
    "/forms/proposal",
    response_model=FormProposal,
    response_model_exclude_none=True,
    responses={
        429: {"description": "Too many requests now or today"},
        502: {"description": "The AI gave no usable form"},
    },
)
def propose_form(siteId: str, body: FormRequest, caller: Caller):
    """A form written by the AI for the founder to check. Nothing is stored or published."""
    if siteId == B["siteId"]:
        raise HTTPException(403)
    if os.getenv("GRIGO_ROLE") == "be1":
        raise HTTPException(502, "The AI is off on this server")
    from workers.ai.form import write_form
    from workers.ai.provider import usage_task

    try:
        with asking(siteId, "-forms", caller), usage_task(site_id=siteId):
            return write_form(body.request, body.spec.model_dump(exclude_none=True))
    except HTTPException:
        raise
    except Exception:
        # The provider already logged why, without the request.
        raise HTTPException(502, "The form is unavailable") from None


@router.post(
    "/forms/trial",
    response_model=Tried,
    responses={422: {"description": "Invalid request, or detail.fields with a message for each wrong answer"}},
)
def try_form(siteId: str, body: Trial):
    """Check a founder's trial answers like real ones. It opens no store, so nothing can be kept, counted or sent."""
    checked(body.form.model_dump(exclude_none=True), body)
    return Tried()


@router.get(
    "/submissions",
    response_model=ReceivedList,
    responses={404: {"description": "Unknown before"}, **SPLIT},
)
def submissions(siteId: str, before: str | None = None):
    if split():
        raise HTTPException(501, "Forms are unavailable in split DB test mode")
    with form_store() as conn:
        return listing(conn, siteId, before)


@router.post(
    "/submissions/{submissionId}",
    response_model=Received,
    responses={404: {"description": "Unknown submission"}, **SPLIT},
)
def mark_submission(siteId: str, submissionId: str, body: Progress):
    """Mark it done, or received again. Repeating it changes nothing."""
    if split():
        raise HTTPException(501, "Forms are unavailable in split DB test mode")
    with form_store() as conn:
        return mark(conn, siteId, submissionId, body.status)
