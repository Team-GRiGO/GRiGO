import json
from time import time
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query
from jobs import save_draft
from pydantic import Field
from sites import Caller

from packages import creator, workspaces
from packages import marketplace as market
from packages.local import db, get, once, put
from packages.sitespec import Page, Strict

router = APIRouter(prefix="/v1/marketplace")


class Like(Strict):
    liked: bool


class Receive(Strict):
    version: int = Field(ge=1)


class MarketItem(Strict):
    id: str
    version: int
    kind: Literal["template", "article", "prompt"]
    title: str
    description: str
    author: str
    source: str | None = None
    license: str
    price: int
    modules: list[str]
    spec: Page | None = None
    content: str | None = None


class MarketProduct(MarketItem):
    # Shown before receiving: what a new copy still needs on this server.
    requirements: list[market.ModuleState]
    likes: int
    liked: bool


class MarketReceipt(Strict):
    id: str
    item: MarketItem
    refunded: bool
    used: bool
    siteId: str | None = None


class MarketCredit(Strict):
    id: str
    amount: int
    reason: str
    at: str


class MarketCatalog(Strict):
    items: list[MarketProduct]
    nextOffset: int | None = None
    balance: int
    creditHistory: list[MarketCredit]
    receipts: list[MarketReceipt]


def product(c, user, item_id):
    data = market.item(item_id, c)
    requirements = market.module_states(data["modules"], data.get("spec"))
    if data["price"]:
        data.pop("content", None)
        data.pop("spec", None)
    likes = c.execute(
        "SELECT COUNT(*) FROM records WHERE site=? AND kind=? AND data=?",
        ("marketplace", "like:" + item_id, "true"),
    ).fetchone()[0]
    return dict(
        **data,
        requirements=requirements,
        likes=likes,
        liked=get(c, "marketplace", "like:" + item_id, user) is True,
    )


def products(c, user, items):
    if not items:
        return []
    like_kinds = ["like:" + data["id"] for data in items]
    placeholders = ",".join("?" for _ in like_kinds)
    counts = dict(
        c.execute(
            f"SELECT kind, COUNT(*) FROM records "
            f"WHERE site=? AND kind IN ({placeholders}) AND data=? GROUP BY kind",
            ("marketplace", *like_kinds, "true"),
        ).fetchall()
    )
    liked = {
        row[0]
        for row in c.execute(
            f"SELECT kind FROM records "
            f"WHERE site=? AND kind IN ({placeholders}) AND id=? AND data=?",
            ("marketplace", *like_kinds, user, "true"),
        ).fetchall()
    }
    result = []
    for data in items:
        row = dict(data)
        requirements = market.module_states(row["modules"], row.get("spec"))
        if row["price"]:
            row.pop("content", None)
            row.pop("spec", None)
        kind = "like:" + row["id"]
        result.append(
            dict(
                **row,
                requirements=requirements,
                likes=counts.get(kind, 0),
                liked=kind in liked,
            )
        )
    return result


def receipt_sources(c, user):
    rows = c.execute(
        "SELECT id, data FROM records WHERE site=? AND kind=?",
        (user, "market-receipt-meta"),
    ).fetchall()
    out = {}
    for rid, raw in rows:
        meta = json.loads(raw)
        if "source" in meta:
            out[rid] = meta["source"]
    return out


def receipt_view(receipt, source=None):
    # Receipts from the first prototype already exposed their contents.
    used = receipt.get("used", True)
    item = dict(receipt["item"])
    if source is not None and "source" not in item:
        item["source"] = source
    if receipt["refunded"] or not used:
        item.pop("content", None)
        if item.get("price"):
            item.pop("spec", None)
    return {**receipt, "item": item, "used": used}


def receipt_view_for(c, user, receipt):
    meta = get(c, user, "market-receipt-meta", receipt["id"])
    return receipt_view(receipt, meta.get("source") if meta else None)


def receipt_of(c, user, receipt_id):
    receipt = get(c, user, "market-receipt", receipt_id)
    if receipt is None:
        raise HTTPException(404, "MARKET_RECEIPT_NOT_FOUND")
    return receipt


@router.get("", response_model=MarketCatalog, response_model_exclude_none=True)
def catalog(
    user: Caller,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    with db(read_only=True) as c:
        granted = get(c, user.userId, "market-credit", "initial") is not None
    if not granted:
        with db() as c:
            market.grant(c, user.userId)
    with db(read_only=True) as c:
        sources = receipt_sources(c, user.userId)
        fetched = market.catalog_items(c, limit=limit + 1, offset=offset)
        page = fetched[:limit]
        next_offset = offset + limit if len(fetched) > limit else None
        return {
            "items": products(c, user.userId, page),
            "nextOffset": next_offset,
            "balance": market.balance(c, user.userId),
            "creditHistory": market.records(c, user.userId, "market-credit"),
            "receipts": [
                receipt_view(r, sources.get(r["id"]))
                for r in market.records(c, user.userId, "market-receipt")
            ],
        }


@router.post(
    "/items/{item_id}/like",
    response_model=MarketProduct,
    response_model_exclude_none=True,
)
def like(item_id: str, body: Like, user: Caller):
    with db() as c:
        market.item(item_id, c)
        put(c, "marketplace", "like:" + item_id, user.userId, body.liked)
        return product(c, user.userId, item_id)


@router.post(
    "/items/{item_id}/receive",
    response_model=MarketReceipt,
    response_model_exclude_none=True,
)
def receive(
    item_id: str,
    body: Receive,
    user: Caller,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    with db() as c:

        def create(receipt_id):
            data = market.item(item_id, c)
            if data["version"] != body.version:
                raise HTTPException(409, "MARKET_VERSION_CHANGED")
            for receipt in market.records(c, user.userId, "market-receipt"):
                if (
                    not receipt["refunded"]
                    and receipt["item"]["id"] == item_id
                    and receipt["item"]["version"] == body.version
                ):
                    return receipt["id"]
            if data["price"]:
                market.debit(
                    c,
                    user.userId,
                    "purchase:" + receipt_id,
                    data["price"],
                    data["title"],
                )
            source = data.get("source")
            stored_item = {k: v for k, v in data.items() if k != "source"}
            receipt = {"id": receipt_id, "item": stored_item, "refunded": False, "used": False}
            put(c, user.userId, "market-receipt", receipt_id, receipt)
            if source is not None:
                put(c, user.userId, "market-receipt-meta", receipt_id, {"source": source})
            return receipt_id

        receipt_id = once(
            c,
            user.userId,
            "market-receive",
            idempotency_key,
            {"itemId": item_id, "version": body.version},
            create,
        )
        if isinstance(receipt_id, dict):
            receipt_id = receipt_id["id"]
        return receipt_view_for(c, user.userId, receipt_of(c, user.userId, receipt_id))


@router.post(
    "/receipts/{receipt_id}/use",
    response_model=MarketReceipt,
    response_model_exclude_none=True,
)
def use(receipt_id: str, user: Caller):
    with db() as c:
        receipt = receipt_of(c, user.userId, receipt_id)
        if receipt["refunded"]:
            raise HTTPException(409, "MARKET_REFUNDED")
        if receipt.get("used", True):
            return receipt_view_for(c, user.userId, receipt)
        data = receipt["item"]
        # Block first-time use of a suspended external creator item; already-used sites stay intact.
        if data["id"] not in market.CATALOG:
            ext = creator.get_item(c, data["id"])
            if ext and ext["status"] == "suspended":
                raise HTTPException(409, "MARKET_ITEM_SUSPENDED")
        if data["kind"] == "template":
            default = user.siteId or workspaces.assignment(c, user.userId)
            workspace = workspaces.create_workspace(
                c, user.userId, default, data["title"]
            )
            site = workspace["siteId"]
            spec = data["spec"]
            put(
                c,
                site,
                "job",
                receipt_id,
                {
                    "jobId": receipt_id,
                    "status": "succeeded",
                    "spec": spec,
                    "revision": 1,
                    "baseRelease": None,
                },
            )
            save_draft(c, site, receipt_id, spec)
            put(
                c,
                site,
                "market-template-job",
                receipt_id,
                {
                    "itemId": data["id"],
                    "version": data["version"],
                    "modules": data["modules"],
                    "createdAt": time(),
                },
            )
            receipt["siteId"] = site
        receipt["used"] = True
        put(c, user.userId, "market-receipt", receipt_id, receipt)
        return receipt_view_for(c, user.userId, receipt)


@router.post(
    "/receipts/{receipt_id}/refund",
    response_model=MarketReceipt,
    response_model_exclude_none=True,
)
def refund(receipt_id: str, user: Caller):
    with db() as c:
        receipt = receipt_of(c, user.userId, receipt_id)
        if receipt["item"]["price"] and not receipt["refunded"]:
            if receipt.get("used", True):
                raise HTTPException(409, "MARKET_ALREADY_USED")
            market.entry(
                c,
                user.userId,
                "refund:" + receipt_id,
                receipt["item"]["price"],
                "구매 반환",
            )
            receipt["refunded"] = True
            put(c, user.userId, "market-receipt", receipt_id, receipt)
        return receipt_view_for(c, user.userId, receipt)


@router.post("/creator/submissions", status_code=201)
def create_submission(
    body: creator.CreatorSubmissionInput,
    user: Caller,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    """Submit external creator content for review with source, license, and script checks."""
    with db() as c:
        return creator.submit_new(c, user.userId, body, idempotency_key)


@router.post("/creator/submissions/{item_id}/versions", status_code=201)
def create_submission_version(
    item_id: str,
    body: creator.CreatorVersionInput,
    user: Caller,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    """Submit an updated version of an existing creator item for re-review."""
    with db() as c:
        return creator.submit_version(c, user.userId, item_id, body, idempotency_key)


@router.get("/creator/submissions")
def my_submissions(
    user: Caller,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """List the caller's own creator submissions with version summaries and appeals."""
    with db(read_only=True) as c:
        return {
            "items": creator.list_submissions(
                c,
                creator_id=user.userId,
                include_reports=False,
                public_view=True,
                limit=limit,
                offset=offset,
            )
        }


@router.get("/creator/submissions/{item_id}")
def my_submission_detail(item_id: str, user: Caller):
    """Return full submission detail including version spec/content for the owning creator."""
    with db(read_only=True) as c:
        return creator.get_submission_detail(
            c, item_id, creator_id=user.userId, include_reports=False, public_view=True
        )


@router.get("/creator/submissions/{item_id}/versions/{version}")
def my_submission_version(item_id: str, version: int, user: Caller):
    """Return a single version payload (including spec/content) for the owning creator."""
    with db(read_only=True) as c:
        return creator.get_version_detail(
            c, item_id, version, creator_id=user.userId, public_view=True
        )


@router.post("/items/{item_id}/report", status_code=201)
def report_item(
    item_id: str,
    body: creator.ReportInput,
    user: Caller,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    """Report a marketplace item for copyright, malicious content, spam, or policy issues."""
    with db() as c:
        return creator.submit_report(c, user.userId, item_id, body, idempotency_key)


@router.post("/creator/submissions/{item_id}/appeals", status_code=201)
def appeal_submission(item_id: str, body: creator.AppealInput, user: Caller):
    """Submit an appeal for a rejected or suspended creator item."""
    with db() as c:
        return creator.submit_appeal(c, user.userId, item_id, body)
