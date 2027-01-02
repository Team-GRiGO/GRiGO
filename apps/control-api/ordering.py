from fastapi import APIRouter, Depends, HTTPException

from packages import catalog, orders
from packages.local import owner
from packages.sitespec import Strict
from packages.visits import split


def ready():
    if split():
        raise HTTPException(501, "Orders are unavailable in split DB test mode")


router = APIRouter(
    prefix="/v1/sites/{siteId}/ordering",
    dependencies=[Depends(owner), Depends(ready)],
    responses={501: {"description": "Orders unavailable in split DB test mode"}},
)


class OrderingSwitch(Strict):
    open: bool


class Stock(Strict):
    itemId: str
    # Null until the founder puts the item on sale.
    left: int | None


@router.get("", response_model=OrderingSwitch)
def switch(siteId: str):
    with orders.order_store() as conn:
        return {"open": orders.accepting(conn, siteId)}


@router.post(
    "",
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


@router.get("/stock", response_model=list[Stock])
def stock(siteId: str):
    """What can still be ordered of every item. Live orders are already taken off."""
    with orders.order_store() as conn:
        return orders.stock(conn, siteId)


@router.post(
    "/stock/{itemId}",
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
