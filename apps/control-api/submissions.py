import os
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from jobs import Caller, asking
from pydantic import Field

from packages.forms import accepting, checked, enabled, form_store, listing, set_open
from packages.local import db, owner
from packages.sitespec import B, FormConfig, Page, Strict
from packages.visits import split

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


class Received(Strict):
    submissionId: str
    receivedAt: datetime
    releaseId: str
    status: Literal["received"]
    answers: list[Answer]


class ReceivedList(Strict):
    items: list[Received]
    # Send it as before to get the older ones. Null on the last page.
    next: str | None


@router.get("/forms", response_model=FormSwitch)
def forms(siteId: str):
    with db() as conn:
        return {"open": accepting(conn, siteId)}


@router.post(
    "/forms",
    response_model=FormSwitch,
    responses={503: {"description": "This server may not take submissions yet"}, **SPLIT},
)
def update_forms(siteId: str, body: FormSwitch):
    """Open or close the form at once. Closing keeps the submissions already stored."""
    if split():
        raise HTTPException(501, "Forms are unavailable in split DB test mode")
    if body.open and not enabled():
        raise HTTPException(503, "Forms are not ready on this server")
    with db() as conn:
        set_open(conn, siteId, body.open)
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
