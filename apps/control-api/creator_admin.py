"""Operator review, suspension, report resolution, and appeal decisions for creator submissions (#193)."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from packages import creator
from packages.admin_login import Operator, operator
from packages.local import db
from packages.login import founder_session

AdminCaller = Annotated[Operator, Depends(operator)]
router = APIRouter(prefix="/v1/admin/marketplace", dependencies=[Depends(operator)])


def _require_admin(op: Operator) -> None:
    if op.role != "admin":
        raise HTTPException(403, "Admin role required")


@router.get("/submissions")
def list_submissions(
    status: Literal["pending", "approved", "rejected", "suspended"] | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """List creator submissions with version summaries (without full spec/content payloads)."""
    with db(read_only=True) as c:
        return {"items": creator.list_submissions(c, status=status, limit=limit, offset=offset)}


@router.get("/submissions/{item_id}")
def get_submission(item_id: str):
    """Return full submission detail including version spec/content, reports, and appeals."""
    with db(read_only=True) as c:
        return creator.get_submission_detail(c, item_id)


@router.get("/submissions/{item_id}/versions/{version}")
def get_submission_version(item_id: str, version: int):
    """Return a single creator version payload (including spec/content) for operator review."""
    with db(read_only=True) as c:
        return creator.get_version_detail(c, item_id, version)


@router.post("/submissions/{item_id}/versions/{version}/review")
def review_version(
    item_id: str,
    version: int,
    body: creator.ReviewDecision,
    op: AdminCaller,
    request: Request,
):
    """Approve or reject a pending creator version. Self-approval is forbidden."""
    _require_admin(op)
    founder = founder_session(request)
    with db() as c:
        return creator.review_version(
            c,
            op.userId,
            item_id,
            version,
            body,
            request_founder_id=founder.userId if founder else None,
        )


@router.post("/submissions/{item_id}/suspend")
def suspend_submission(
    item_id: str,
    body: creator.SuspendInput,
    op: AdminCaller,
    request: Request,
):
    """Suspend distribution of a creator item; blocks new downloads while keeping existing uses."""
    _require_admin(op)
    founder = founder_session(request)
    with db() as c:
        return creator.suspend_item(
            c,
            op.userId,
            item_id,
            body.reason,
            request_founder_id=founder.userId if founder else None,
        )


@router.get("/reports")
def list_reports(
    status: Literal["open", "resolved", "dismissed"] | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    with db(read_only=True) as c:
        return {"items": creator.list_reports(c, status=status, limit=limit, offset=offset)}


@router.post("/reports/{item_id}/{report_id}")
def resolve_report(
    item_id: str,
    report_id: str,
    body: creator.ReportResolution,
    op: AdminCaller,
    request: Request,
):
    """Resolve or dismiss a report, optionally suspending the item in the same transaction."""
    _require_admin(op)
    founder = founder_session(request)
    with db() as c:
        return creator.resolve_report(
            c,
            op.userId,
            item_id,
            report_id,
            body,
            request_founder_id=founder.userId if founder else None,
        )


@router.get("/appeals")
def list_appeals(
    status: Literal["open", "upheld", "denied"] | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    with db(read_only=True) as c:
        return {"items": creator.list_appeals(c, status=status, limit=limit, offset=offset)}


@router.post("/appeals/{item_id}/{appeal_id}")
def decide_appeal(
    item_id: str,
    appeal_id: str,
    body: creator.AppealDecision,
    op: AdminCaller,
    request: Request,
):
    """Uphold or deny a creator appeal. Self-review is forbidden."""
    _require_admin(op)
    founder = founder_session(request)
    with db() as c:
        return creator.decide_appeal(
            c,
            op.userId,
            item_id,
            appeal_id,
            body,
            request_founder_id=founder.userId if founder else None,
        )
