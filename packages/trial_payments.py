"""Local checkout rehearsal. No live processor, real credentials or revenue writes."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from packages.local import get, once, put
from packages.visits import live_page

# Standing in for the order service until #206 and #207 expose a server quotation.
CATALOG = {
    "kit": {"label": "만들기 키트", "unitPrice": 12000, "stock": 25},
    "class": {"label": "체험 수업", "unitPrice": 18000, "stock": 10},
}
CURRENCY = "KRW"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Connect(Strict):
    mode: Literal["test"]
    merchant: Literal["test-1", "test-2"]
    enabled: bool


class Purchase(Strict):
    sku: Literal["kit", "class"]
    quantity: int = Field(ge=1, le=5)
    expectedAmount: int = Field(ge=1)
    currency: Literal["KRW"]
    releaseId: str = Field(min_length=1, max_length=150)
    connection: int = Field(ge=1)
    simulate: Literal["approve", "decline", "timeout"] = "approve"


class ReceiptLookup(Strict):
    orderId: str = Field(pattern=r"^[0-9a-f]{32}$")


class Refund(Strict):
    amount: int = Field(ge=1)
    expectedRefunded: int = Field(ge=0)
    lostResponse: bool = False


def settings(conn, site):
    return get(conn, site, "trial-merchant", "active") or {
        "enabled": False,
        "mode": "test",
        "merchant": "test-1",
        "version": 0,
    }


def connect(conn, site, change):
    current = settings(conn, site)
    config = change.model_dump()
    if any(config[k] != current[k] for k in config):
        current = {**config, "version": current["version"] + 1}
        put(conn, site, "trial-merchant", "active", current)
    return current


def remaining(conn, site, sku):
    return CATALOG[sku]["stock"] - (get(conn, site, "trial-reserved", sku) or 0)


def offer(conn, site):
    cfg = settings(conn, site)
    active = live_page(conn, site)
    if not cfg["enabled"] or not active:
        raise HTTPException(404, "TRIAL_UNAVAILABLE")
    items = [
        {**item, "sku": sku, "stock": remaining(conn, site, sku)}
        for sku, item in CATALOG.items()
    ]
    return {
        "releaseId": active["releaseId"],
        "currency": CURRENCY,
        "items": items,
        "connection": cfg["version"],
        "mode": "test",
    }


def order(conn, site, oid):
    item = get(conn, site, "trial-order", oid)
    if not item:
        raise HTTPException(404, "UNKNOWN_ORDER")
    return item


def _event(conn, site, item, pending):
    action = pending["request"]
    event = {
        "action": action,
        "orderId": item["orderId"],
        "state": item["state"],
        "refunded": item["refunded"],
        "amount": item["amount"],
        "mode": "test",
    }
    key = item["orderId"] + ":" + action
    put(conn, site, "trial-ledger", key, event)
    # Queue in the same transaction. Only a local test worker may consume these.
    # No proof of consent on an older pending request means no dispatch.
    put(conn, site, "trial-outbox", key, {
        **event, "delivery": "pending", "generation": pending.get("noticeGeneration"),
    })


def reconcile(conn, site, oid):
    """A notification only triggers a read. Never trust a caller's amount or status."""
    item = order(conn, site, oid)
    receipt = get(conn, site, "trial-provider", oid)
    if not receipt or any(
        receipt.get(k) != item[k]
        for k in ("orderId", "merchant", "connection", "currency", "amount", "mode")
    ):
        raise HTTPException(409, "RECEIPT_MISMATCH")
    pending = item.get("pending")
    if not pending:
        expected = "declined" if item["state"] == "FAILED" else "approved"
        if (
            receipt.get("decision") != expected
            or receipt.get("refunded") != item["refunded"]
        ):
            raise HTTPException(409, "RECEIPT_MISMATCH")
        return item
    if receipt.get("request") != pending["request"]:
        raise HTTPException(409, "RECEIPT_MISMATCH")
    total = item["refunded"] + pending["refund"]
    if (
        receipt.get("refunded") != total
        or total > item["amount"]
        or receipt.get("decision") not in ("approved", "declined")
        or (pending["refund"] and receipt["decision"] != "approved")
    ):
        raise HTTPException(409, "RECEIPT_MISMATCH")
    if receipt["decision"] == "declined":
        item["state"] = "FAILED"
    elif total == item["amount"]:
        item["state"] = "CANCELLED"
    elif total:
        item["state"] = "PARTIAL"
    else:
        item["state"] = "PAID"
    if item["state"] in {"FAILED", "CANCELLED"}:
        count = get(conn, site, "trial-reserved", item["sku"])
        put(conn, site, "trial-reserved", item["sku"], count - item["quantity"])
    item["refunded"] = total
    item.pop("pending")
    put(conn, site, "trial-order", oid, item)
    _event(conn, site, item, pending)
    return item


def _send(conn, site, item, request, refund, decision, lost):
    # The simulator stores a durable provider-side answer even on a lost response.
    oid = item["orderId"]
    provider = {
        k: item[k]
        for k in ("orderId", "amount", "currency", "merchant", "connection", "mode")
    }
    provider.update(
        decision=decision, request=request, refunded=item["refunded"] + refund
    )
    put(conn, site, "trial-provider", oid, provider)
    # Freeze each attempt's consent, including refunds, before the response
    # can be lost. A later status check must never opt in to a new channel.
    channel = get(conn, site, "trial-channel", "current") or {}
    item.update(state="UNKNOWN", pending={
        "request": request,
        "refund": refund,
        "noticeGeneration": channel.get("generation") if channel.get("state") == "verified" else None,
    })
    put(conn, site, "trial-order", oid, item)
    if not lost:
        reconcile(conn, site, oid)
    return oid


def attempt_key(token):
    # Random visitor-side idempotency value. Do not expose it in listings or URLs.
    return hashlib.sha256(token.encode()).hexdigest()


def place(conn, site, visitor, key, body):
    # A retry cannot migrate an already used request key to a replacement
    # browser cookie, even if the response never reached the original tab.
    claim = attempt_key(key)
    if get(conn, site, "trial-buyer", claim) not in (None, visitor):
        raise HTTPException(409, "VISITOR_CHANGED")

    def create(oid):
        put(conn, site, "trial-buyer", claim, visitor)
        previous = get(conn, site, "trial-visit", visitor)
        if previous and order(conn, site, previous)["state"] == "UNKNOWN":
            raise HTTPException(409, "RECONCILE_FIRST")
        catalog = offer(conn, site)
        if (
            catalog["releaseId"] != body.releaseId
            or catalog["connection"] != body.connection
        ):
            raise HTTPException(409, "QUOTE_CHANGED")
        product = CATALOG[body.sku]
        amount = product["unitPrice"] * body.quantity
        if amount != body.expectedAmount:
            raise HTTPException(409, "QUOTE_CHANGED")
        left = remaining(conn, site, body.sku)
        if left < body.quantity:
            raise HTTPException(409, "NOT_ENOUGH_STOCK")
        put(
            conn,
            site,
            "trial-reserved",
            body.sku,
            product["stock"] - left + body.quantity,
        )
        put(conn, site, "trial-visit", visitor, oid)
        put(conn, site, "trial-order-visitor", oid, visitor)
        form = live_page(conn, site)["spec"].get("form")
        from packages.forms import form_version

        item = {
            "orderId": oid,
            "created": datetime.now(UTC).isoformat(),
            "sku": body.sku,
            "label": product["label"],
            "unitPrice": product["unitPrice"],
            "quantity": body.quantity,
            "amount": amount,
            "currency": CURRENCY,
            "refunded": 0,
            "releaseId": body.releaseId,
            "merchant": settings(conn, site)["merchant"],
            "mode": "test",
            "connection": body.connection,
            "policy": "test-refund-v1",
            "formVersion": form_version(form) if form else None,
        }
        return _send(
            conn,
            site,
            item,
            "approve",
            0,
            "declined" if body.simulate == "decline" else "approved",
            body.simulate == "timeout",
        )

    oid = once(
        conn,
        site,
        "trial-buy",
        attempt_key(visitor + ":" + key),
        body.model_dump(),
        create,
    )
    return order(conn, site, oid)


def visitor_status(conn, site, visitor, key=None, lookup=None):
    if lookup is not None:
        oid = lookup.orderId
        if key is not None or get(conn, site, "trial-order-visitor", oid) != visitor:
            raise HTTPException(404, "UNKNOWN_ORDER")
    elif key is not None:
        # An interrupted POST may not have reached the server at all. Never present
        # the previous order as proof of the attempted purchase.
        saved = get(conn, site, "trial-buy-key", attempt_key(visitor + ":" + key))
        oid = saved and saved["result"]
    else:
        oid = get(conn, site, "trial-visit", visitor)
    if not oid:
        raise HTTPException(404, "UNKNOWN_ORDER")
    return reconcile(conn, site, oid)


def refund(conn, site, oid, key, body):
    def create(request):
        item = order(conn, site, oid)
        if item["state"] == "UNKNOWN":
            raise HTTPException(409, "RECONCILE_FIRST")
        if item["refunded"] != body.expectedRefunded:
            raise HTTPException(409, "REFUND_CHANGED")
        if (
            item["state"] not in ("PAID", "PARTIAL")
            or item["refunded"] + body.amount > item["amount"]
        ):
            raise HTTPException(409, "INVALID_REFUND")
        # Check the original merchant and captured total before any refund.
        reconcile(conn, site, oid)
        return _send(
            conn, site, item, request, body.amount, "approved", body.lostResponse
        )

    once(
        conn,
        site,
        "trial-refund",
        attempt_key(key),
        {"id": oid, **body.model_dump()},
        create,
    )
    return order(conn, site, oid)


def owner_view(item):
    if "pending" not in item:
        return item
    return {
        **item,
        "pending": {k: item["pending"][k] for k in ("request", "refund")},
    }


def dashboard(conn, site, *, before=None, limit=50, unknown_only=False, order_id=None):
    if order_id:
        if before or unknown_only:
            raise HTTPException(422, "INVALID_ORDER_FILTER")
        orders = [order(conn, site, order_id)]
    else:
        # SQLite REPLACE changes rowid on reconciliation and refunds. Seek on
        # immutable keys, including the ID to disambiguate identical timestamps.
        sql = "SELECT data FROM records WHERE site=? AND kind='trial-order'"
        params = [site]
        if unknown_only:
            sql += " AND json_extract(data, '$.state')='UNKNOWN'"
        if before:
            cursor = order(conn, site, before)
            sql += " AND (json_extract(data, '$.created'), id) < (?, ?)"
            params.extend([cursor["created"], before])
        sql += " ORDER BY json_extract(data, '$.created') DESC, id DESC LIMIT ?"
        orders = [json.loads(row[0]) for row in conn.execute(sql, (*params, limit + 1))]
    return {
        "connection": settings(conn, site),
        "orders": [owner_view(item) for item in orders[:limit]],
        "nextCursor": orders[limit - 1]["orderId"] if len(orders) > limit else None,
    }
