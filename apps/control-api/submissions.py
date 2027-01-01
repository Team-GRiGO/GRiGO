from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from packages.forms import accepting, enabled, form_store, listing, set_open
from packages.local import db, owner
from packages.sitespec import Strict
from packages.visits import split

router = APIRouter(prefix="/v1/sites/{siteId}", dependencies=[Depends(owner)])
SPLIT = {501: {"description": "Forms unavailable in split DB test mode"}}


class FormSwitch(Strict):
    open: bool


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
