from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException
from jobs import save_draft
from pydantic import Field
from sites import Caller

from packages import marketplace as market
from packages import workspaces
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
    license: str
    price: int
    modules: list[str]
    spec: Page | None = None
    content: str | None = None


class MarketProduct(MarketItem):
    likes: int
    liked: bool


class MarketReceipt(Strict):
    id: str
    item: MarketItem
    refunded: bool
    siteId: str | None = None


class MarketCredit(Strict):
    id: str
    amount: int
    reason: str
    at: str


class MarketCatalog(Strict):
    items: list[MarketProduct]
    balance: int
    creditHistory: list[MarketCredit]
    receipts: list[MarketReceipt]


def product(c, user, item_id):
    data = market.item(item_id)
    if data["price"]:
        data.pop("content", None)
    likes = market.records(c, "marketplace", "like:" + item_id)
    return dict(
        **data,
        likes=sum(value is True for value in likes),
        liked=get(c, "marketplace", "like:" + item_id, user) is True,
    )


@router.get("", response_model=MarketCatalog, response_model_exclude_none=True)
def catalog(user: Caller):
    with db() as c:
        market.grant(c, user.userId)
        return {
            "items": [product(c, user.userId, key) for key in market.CATALOG],
            "balance": market.balance(c, user.userId),
            "creditHistory": market.records(c, user.userId, "market-credit"),
            "receipts": market.records(c, user.userId, "market-receipt"),
        }


@router.post("/items/{item_id}/like", response_model=MarketProduct, response_model_exclude_none=True)
def like(item_id: str, body: Like, user: Caller):
    market.item(item_id)
    with db() as c:
        put(c, "marketplace", "like:" + item_id, user.userId, body.liked)
        return product(c, user.userId, item_id)


@router.post("/items/{item_id}/receive", response_model=MarketReceipt, response_model_exclude_none=True)
def receive(
    item_id: str,
    body: Receive,
    user: Caller,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    with db() as c:

        def create(receipt_id):
            data = market.item(item_id)
            if data["version"] != body.version:
                raise HTTPException(409, "MARKET_VERSION_CHANGED")
            if data["price"]:
                market.debit(
                    c,
                    user.userId,
                    "purchase:" + receipt_id,
                    data["price"],
                    data["title"],
                )
            receipt = {"id": receipt_id, "item": data, "refunded": False}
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
                receipt["siteId"] = site
            put(c, user.userId, "market-receipt", receipt_id, receipt)
            return receipt

        return once(
            c,
            user.userId,
            "market-receive",
            idempotency_key,
            {"itemId": item_id, "version": body.version},
            create,
        )


@router.post("/receipts/{receipt_id}/refund", response_model=MarketReceipt, response_model_exclude_none=True)
def refund(receipt_id: str, user: Caller):
    with db() as c:
        receipt = get(c, user.userId, "market-receipt", receipt_id)
        if receipt is None:
            raise HTTPException(404, "MARKET_RECEIPT_NOT_FOUND")
        if receipt["item"]["price"] and not receipt["refunded"]:
            market.entry(
                c,
                user.userId,
                "refund:" + receipt_id,
                receipt["item"]["price"],
                "구매 반환",
            )
            receipt["refunded"] = True
            put(c, user.userId, "market-receipt", receipt_id, receipt)
        return receipt
