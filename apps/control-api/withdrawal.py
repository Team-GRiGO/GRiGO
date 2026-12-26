"""Opt-in local preview of founder withdrawal. No site or member deletion."""

from datetime import UTC, datetime, timedelta
from os import getenv
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import StrictBool

from packages import oauth
from packages.local import get, put
from packages.login import Founder, digest, login_store
from packages.sitespec import Strict

router = APIRouter(prefix="/v1/auth")


class Withdrawal(Strict):
    confirm: StrictBool


class Receipt(Strict):
    status: Literal["mock_pending"]
    scheduledAt: datetime


@router.post("/withdrawal", status_code=202, response_model=Receipt)
def request_withdrawal(
    body: Withdrawal,
    request: Request,
    response: Response,
    idempotency_key: str = Header(min_length=1, max_length=128),
):
    if getenv("GRIGO_MOCK_WITHDRAWAL") != "1" or oauth.real_login(True):
        raise HTTPException(404, "Withdrawal preview disabled")
    if request.headers.get("origin") != "http://127.0.0.1:3000":
        raise HTTPException(403, "Studio origin required")
    if not body.confirm or not idempotency_key.strip():
        raise HTTPException(422, "Explicit confirmation and request key required")
    sid = request.cookies.get("grigo_founder")
    if not sid:
        raise HTTPException(401, "Founder login required")

    # A lost response may leave the original cookie on the client. Only that
    # cookie and the original request key together can replay the receipt.
    session_id = digest("mock:" + sid)
    replay_id = digest(session_id + ":" + idempotency_key)
    with login_store() as conn:
        row = conn.execute(
            "SELECT value FROM logins WHERE site='studio' AND kind='session' AND id=?",
            (session_id,),
        ).fetchone()
        if not row:
            receipt = get(conn, "studio", "mock-withdrawal-replay", replay_id)
            if not receipt:
                raise HTTPException(401, "Founder login required")
        else:
            user_id = Founder.model_validate_json(row[0]).userId
            receipt = get(conn, "studio", "mock-withdrawal", user_id)
            if not receipt:
                receipt = Receipt(
                    status="mock_pending",
                    scheduledAt=datetime.now(UTC) + timedelta(days=14),
                ).model_dump(mode="json")
                put(conn, "studio", "mock-withdrawal", user_id, receipt)
            put(conn, "studio", "mock-withdrawal-replay", replay_id, receipt)
            conn.execute(
                "DELETE FROM logins WHERE site='studio' AND kind='session' "
                "AND json_extract(value, '$.userId')=?",
                (user_id,),
            )
    response.delete_cookie("grigo_founder", httponly=True)
    response.headers["Cache-Control"] = "no-store"
    return receipt
