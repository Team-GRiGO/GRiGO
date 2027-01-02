"""Incidents of published pages, and the operator's approval to restore one."""

from datetime import UTC, datetime
from typing import Annotated

import releases
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request
from pydantic import Field

from packages.admin_login import Operator, mfa_until, operator
from packages.incidents import (
    INCIDENT,
    Incident,
    change,
    checked_at,
    incidents,
    refresh_after_target_rejection,
    settle,
    unchecked_sites,
)
from packages.local import db, get, once, publication_db
from packages.page_links import LinkUnavailable
from packages.sitespec import Strict

Caller = Annotated[Operator, Depends(operator)]
router = APIRouter(prefix="/v1/admin/incidents", dependencies=[Depends(operator)])


class IncidentFeed(Strict):
    asOf: datetime
    # Until when this login may approve a restore. None asks for a new login.
    mfaUntil: datetime | None
    # When the checker last ran. None or an old time means no incident can be found.
    checkedAt: datetime | None
    # Sites whose published page could not be checked yet. Their state is unknown.
    uncheckedSites: int
    incidents: list[Incident]


class Approval(Strict):
    version: int = Field(ge=1, strict=True)


@router.get("", response_model=IncidentFeed)
def incident_feed(request: Request):
    until = mfa_until(request)
    # settle() closes and prunes records while listing them.
    with db() as conn:
        settle(conn)
        found = [Incident.model_validate(item) for item in incidents(conn)]
        checked = checked_at(conn)
        unchecked = unchecked_sites(conn)
    return IncidentFeed(
        asOf=datetime.now(UTC),
        mfaUntil=until,
        checkedAt=checked,
        uncheckedSites=unchecked,
        # Open incidents first, so the limit never hides one.
        incidents=sorted(found, key=lambda i: (i.status != "closed", i.openedAt), reverse=True)[:100],
    )


@router.post(
    "/{id}/restore",
    response_model=Incident,
    responses={
        403: {"description": "Viewers cannot approve"},
        404: {"description": "Unknown or expired incident"},
        409: {"description": "The incident or the public page changed"},
        428: {"description": "MFA within the last five minutes required"},
        503: {"description": "Publishing is paused by operators"},
    },
)
def approve_restore(
    id: str,
    body: Approval,
    request: Request,
    caller: Caller,
    background: BackgroundTasks,
    idempotency_key: str = Header(min_length=1),
):
    """Publish the last good version again as a new generation."""
    if caller.role != "admin":
        raise HTTPException(403, "Viewers cannot approve restores")
    if not mfa_until(request):
        raise HTTPException(428, "Recent MFA required")
    with db(read_only=True) as conn:
        known = get(conn, "*", INCIDENT, id)
    if known:
        releases.reconcile(known["siteId"])
    try:
        return _approve(id, body, caller, background, idempotency_key)
    except HTTPException as error:
        if not (
            (error.status_code == 409 and str(error.detail).partition(":")[0] == "STOCK_PHOTO_UNAVAILABLE")
            or (error.status_code == 503 and error.detail == "STOCK_PHOTO_CHECK_FAILED")
            or isinstance(error, LinkUnavailable)
        ):
            raise
        # Roll back any release work first. An operator or the checker may
        # have changed the incident since then, so don't replace a newer decision.
        with db() as conn:
            settle(conn)
            current = get(conn, "*", INCIDENT, id)
            if current and current["status"] == "awaiting_approval" and current["version"] == body.version:
                error = refresh_after_target_rejection(conn, current, error)
        raise error


def _approve(id, body, caller, background, idempotency_key):
    with publication_db() as conn:
        # Closes the incident first if its page was changed or taken down.
        settle(conn)
        if not get(conn, "*", INCIDENT, id):
            raise HTTPException(404, "Incident not found")

        def create(request_id):
            incident = get(conn, "*", INCIDENT, id)
            if (
                incident["status"] != "awaiting_approval"
                or incident["version"] != body.version
            ):
                raise HTTPException(409, "Incident changed")
            site, target = incident["siteId"], incident["target"]
            base, generation = releases.publish_base(conn, site)
            restore = releases.Restore(
                expectedGeneration=incident["generation"],
                targetGeneration=target["generation"],
                targetHash=target["specHash"],
            )
            spec, pages, version = releases.restore_page(conn, site, restore, generation, request_id)
            releases.accept(
                conn, site, request_id, background,
                spec=spec, pages=pages, source=restore.model_dump(),
                baseRelease=base, baseGeneration=generation, releaseId=version, incidentId=id,
            )
            change(
                conn, incident, "restore_approved", actor=caller.userId,
                status="restoring", restoreRequestId=request_id,
            )
            return id

        fields = {"id": id, **body.model_dump(), "userId": caller.userId}
        once(conn, "*", "incident-restore", idempotency_key, fields, create)
        return get(conn, "*", INCIDENT, id)
