from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import computed_field

from packages import catalog, orders
from packages.local import owner
from packages.sitespec import Strict
from packages.visits import split


def ready():
    if split():
        raise HTTPException(501, "Orders are unavailable in split DB test mode")


router = APIRouter(
    prefix="/v1/sites/{siteId}",
    dependencies=[Depends(owner), Depends(ready)],
    responses={501: {"description": "Orders unavailable in split DB test mode"}},
)


class OrderingSwitch(Strict):
    open: bool


class Stock(Strict):
    itemId: str
    # Null until the founder puts the item on sale.
    left: int | None


Status = Literal["waiting", "cancelled", "expired"]


class OrderedItem(Strict):
    itemId: str
    # As they were when ordered.
    name: str
    price: int
    quantity: int


class Order(Strict):
    orderId: str
    orderedAt: datetime
    # A waiting order holds its stock until then. Nothing is paid yet.
    expiresAt: datetime
    status: Status
    cancelledAt: datetime | None
    # Who cancelled it. Null while it waits and after it expired.
    cancelledBy: Literal["member", "founder"] | None
    items: list[OrderedItem]
    # Won, tax included.
    total: int
    name: str
    phone: str

    @computed_field
    @property
    def canCancel(self) -> bool:
        return self.status == "waiting"


class OrderList(Strict):
    items: list[Order]
    # Send it as before to get the older ones. Null on the last page.
    next: str | None


@router.get("/ordering", response_model=OrderingSwitch)
def switch(siteId: str):
    with orders.order_store() as conn:
        return {"open": orders.accepting(conn, siteId)}


@router.post(
    "/ordering",
    response_model=OrderingSwitch,
    responses={
        409: {"description": "LOGIN_CLOSED: open visitor login first"},
        503: {"description": "This server may not take orders yet"},
    },
)
def update(siteId: str, body: OrderingSwitch):
    """Open or close ordering at once. Visitors can still cancel the orders already made."""
    if body.open and not orders.enabled():
        raise HTTPException(503, "Ordering is not ready on this server")
    with orders.order_store() as conn:
        orders.set_open(conn, siteId, body.open)
    return body


@router.get("/ordering/stock", response_model=list[Stock])
def stock(siteId: str):
    """What can still be ordered of every item. Live orders are already taken off."""
    with orders.order_store() as conn:
        return orders.stock(conn, siteId)


@router.post(
    "/ordering/stock/{itemId}",
    response_model=Stock,
    responses={
        404: {"description": "Unknown item"},
        409: {"description": "STOCK_CHANGED: read it again, an order came in between or a retry was already saved"},
    },
)
def set_stock(siteId: str, itemId: catalog.ItemID, body: orders.StockInput):
    """Set how many can still be ordered. 0 means none are left now.

    What a waiting order holds goes back on sale when it is cancelled or expires. Hide the item to stop its sale.
    """
    with orders.order_store() as conn:
        return orders.set_stock(conn, siteId, itemId, body)


@router.get("/orders", response_model=OrderList, responses={404: {"description": "Unknown before"}})
def listing(siteId: str, before: str | None = None, status: Status | None = None):
    """The newest 50 orders of the site. Keep the same status while reading the older pages."""
    with orders.order_store() as conn:
        return orders.listing(conn, siteId, None, before, status=status)


@router.get("/orders/{orderId}", response_model=Order, responses={404: {"description": "Unknown order"}})
def order(siteId: str, orderId: str):
    with orders.order_store() as conn:
        return orders.mine(conn, siteId, None, orderId)


@router.post("/orders/{orderId}/cancel", response_model=Order, responses={404: {"description": "Unknown order"}})
def cancel(siteId: str, orderId: str):
    """Cancel a waiting order and give its stock back once. Nobody tells the visitor.

    An order that already ended is returned as it is, so it is safe to repeat.
    """
    with orders.order_store() as conn:
        return orders.cancel(conn, siteId, None, orderId)
