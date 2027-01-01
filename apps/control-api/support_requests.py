"""Explicit support requests from signed-in founders and the operations inbox."""

import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import Field

from packages.admin_login import Operator, operator
from packages.local import db, get, once, put
from packages.login import digest, founder_session
from packages.oauth import real_login
from packages.sitespec import Strict
from packages.workspaces import approved

KIND = "support-request"
# New requests one founder can send per day in Korea. Retries do not count.
DAILY_LIMIT = 10
Status = Literal["open", "in_progress", "resolved"]
Action = Literal["assign", "unassign", "reply", "status"]
Message = Annotated[str, Field(min_length=1, max_length=2000)]
Caller = Annotated[Operator, Depends(operator)]


class SupportSubmission(Strict):
    message: Message
    requestId: UUID


class SupportChange(Strict):
    version: int = Field(ge=1, strict=True)
    action: Action
    reply: Message | None = None
    status: Status | None = None


class FounderSupportRequest(Strict):
    id: str
    message: str
    replies: list[str]
    status: Status
    createdAt: datetime


class SupportSummary(Strict):
    id: str
    status: Status
    assigned: bool
    version: int
    createdAt: datetime
    updatedAt: datetime


class SupportHistoryEntry(Strict):
    action: Literal["created", "assigned", "unassigned", "replied", "status"]
    at: datetime
    actor: str | None
    status: Status


class SupportDetail(SupportSummary):
    message: str
    replies: list[str]
    assignee: str | None
    history: list[SupportHistoryEntry]


class SupportRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def safe(request):
            try:
                return await handle(request)
            except RequestValidationError:
                raise HTTPException(
                    422, "Invalid support request", headers={"Cache-Control": "no-store"}
                ) from None

        return safe


router = APIRouter(route_class=SupportRoute)


def founder_scope(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    founder = founder_session(request)
    if not founder:
        raise HTTPException(401, "Founder login required")
    if real_login(True) and not approved(founder.userId):
        raise HTTPException(403, "Approved team members only")
    return "support:" + digest(founder.userId)


FounderScope = Annotated[str, Depends(founder_scope)]


def require_admin(caller: Caller):
    if caller.role != "admin":
        raise HTTPException(403, "Support details require an administrator", headers={"Cache-Control": "no-store"})
    return caller


Admin = Annotated[Operator, Depends(require_admin)]


def project(model, ticket):
    return model.model_validate({field: ticket[field] for field in model.model_fields})


def record(conn, id):
    ticket = get(conn, "*", KIND, id)
    if ticket is None:
        raise HTTPException(404, "Support request not found")
    return ticket


@router.post("/v1/support/requests", response_model=FounderSupportRequest)
def submit_support_request(body: SupportSubmission, scope: FounderScope):
    def create(id):
        time = datetime.now(UTC)
        day = time.astimezone(timezone(timedelta(hours=9))).date().isoformat()
        count = get(conn, scope, KIND + "-count", day) or 0
        if count >= DAILY_LIMIT:
            raise HTTPException(429, "Daily support request limit reached")
        put(conn, scope, KIND + "-count", day, count + 1)
        now = time.isoformat()
        put(conn, "*", KIND, id, {
            "id": id,
            "message": body.message,
            "replies": [],
            "assignee": None,
            "assigned": False,
            "status": "open",
            "version": 1,
            "createdAt": now,
            "updatedAt": now,
            "history": [{"action": "created", "at": now, "actor": None, "status": "open"}],
        })
        return id

    with db() as conn:
        id = once(conn, scope, KIND, str(body.requestId), {"message": body.message}, create)
        return project(FounderSupportRequest, record(conn, id))


@router.get("/v1/support/requests", response_model=list[FounderSupportRequest])
def founder_support_requests(scope: FounderScope):
    with db() as conn:
        rows = conn.execute(
            "SELECT data FROM records WHERE site=? AND kind=?", (scope, KIND + "-key")
        ).fetchall()
        tickets = [project(FounderSupportRequest, record(conn, json.loads(row[0])["result"])) for row in rows]
    return sorted(tickets, key=lambda ticket: ticket.createdAt, reverse=True)


@router.get("/v1/admin/support/requests", response_model=list[SupportSummary])
def admin_support_requests(caller: Caller):
    # shortcut: scans support records, add indexed pagination as volume grows.
    with db() as conn:
        rows = conn.execute(
            "SELECT data FROM records WHERE site='*' AND kind=?", (KIND,)
        ).fetchall()
    summaries = [project(SupportSummary, json.loads(row[0])) for row in rows]
    return sorted(summaries, key=lambda ticket: ticket.createdAt, reverse=True)


@router.get("/v1/admin/support/requests/{id}", response_model=SupportDetail)
def admin_support_request(id: str, caller: Admin):
    with db() as conn:
        return project(SupportDetail, record(conn, id))


@router.post("/v1/admin/support/requests/{id}", response_model=SupportDetail)
def change_support_request(id: str, body: SupportChange, caller: Admin):
    if (body.reply is not None) != (body.action == "reply") or (
        body.status is not None
    ) != (body.action == "status"):
        raise HTTPException(422, "Invalid support action")
    with db() as conn:
        ticket = record(conn, id)
        if ticket["version"] != body.version:
            raise HTTPException(409, "Support request version changed")

        match body.action:
            case "assign":
                # Any admin can take over, so a request never stays with someone who left.
                if ticket["assignee"] == caller.userId:
                    raise HTTPException(409, "Support request already assigned to you")
                ticket["assignee"] = caller.userId
                ticket["assigned"] = True
                action = "assigned"
            case "unassign":
                if not ticket["assigned"]:
                    raise HTTPException(409, "Support request is not assigned")
                ticket["assignee"] = None
                ticket["assigned"] = False
                action = "unassigned"
            case "reply":
                ticket["replies"].append(body.reply)
                action = "replied"
            case "status":
                if ticket["status"] == body.status:
                    raise HTTPException(409, "Support request already has that status")
                ticket["status"] = body.status
                action = "status"

        now = datetime.now(UTC).isoformat()
        ticket["version"] += 1
        ticket["updatedAt"] = now
        ticket["history"].append({
            "action": action, "at": now, "actor": caller.userId, "status": ticket["status"],
        })
        detail = project(SupportDetail, ticket)
        put(conn, "*", KIND, id, ticket)
        return detail
