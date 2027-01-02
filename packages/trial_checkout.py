"""Routes for a local payment rehearsal. Never mounted by the EC2 gateway."""

import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response

from packages import trial_payments as payments
from packages.local import db, get, owner
from packages.trial_environment import local_only

COOKIE = "grigo_trial_checkout"
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=100)]
OrderId = Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")]


local_checkout = local_only("GRIGO_TRIAL_PAYMENTS")


def visit(request: Request):
    value = request.cookies.get(COOKIE)
    if not value:
        raise HTTPException(403, "VISIT_REQUIRED")
    return payments.attempt_key(value)


management = APIRouter(
    prefix="/v1/sites/{siteId}/trial-payments",
    dependencies=[Depends(local_checkout), Depends(owner)],
)
checkout = APIRouter(
    prefix="/sites/{siteId}/trial-payments", dependencies=[Depends(local_checkout)]
)


@management.get("")
def transactions(
    siteId: str,
    before: OrderId = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 50,
    unknownOnly: bool = False,
    orderId: OrderId = None,
):
    with db() as c:
        return payments.dashboard(
            c, siteId, before=before, limit=limit, unknown_only=unknownOnly, order_id=orderId,
        )


@management.post("/connection")
def connection(siteId: str, body: payments.Connect):
    with db() as c:
        return payments.connect(c, siteId, body)


@management.post("/{orderId}/refund")
def refund(siteId: str, orderId: str, body: payments.Refund, key: Key):
    with db() as c:
        return payments.owner_view(payments.refund(c, siteId, orderId, key, body))


@management.post("/{orderId}/reconcile")
def merchant_status(siteId: str, orderId: str):
    with db() as c:
        return payments.reconcile(c, siteId, orderId)


def buyer_view(item):
    return {
        k: item[k]
        for k in (
            "orderId",
            "label",
            "amount",
            "quantity",
            "currency",
            "state",
            "refunded",
            "mode",
            "releaseId",
        )
    }


@checkout.get("")
def catalog(siteId: str, request: Request, response: Response):
    with db("runtime") as c:
        oid = (
            get(c, siteId, "trial-visit", visit(request))
            if request.cookies.get(COOKIE)
            else None
        )
        try:
            result = payments.offer(c, siteId)
        except HTTPException as error:
            if not oid or error.detail != "TRIAL_UNAVAILABLE":
                raise
            # Closing the store must not remove outstanding buyers' receipts.
            result = {"items": [], "mode": "test", "closed": True}
        if not request.cookies.get(COOKIE):
            response.set_cookie(
                COOKIE,
                secrets.token_urlsafe(),
                httponly=True,
                max_age=28800,
                samesite="strict",
                path="/sites/",
            )
        elif oid:
            result["last"] = buyer_view(payments.order(c, siteId, oid))
        return result


@checkout.post("/orders")
def purchase(siteId: str, request: Request, body: payments.Purchase, key: Key):
    with db("runtime") as c:
        return buyer_view(payments.place(c, siteId, visit(request), key, body))


@checkout.post("/reconcile")
def status(
    siteId: str,
    request: Request,
    lookup: payments.ReceiptLookup | None = None,
    key: Annotated[
        str | None, Header(alias="Idempotency-Key", min_length=1, max_length=100)
    ] = None,
):
    with db("runtime") as c:
        return buyer_view(
            payments.visitor_status(c, siteId, visit(request), key, lookup)
        )
