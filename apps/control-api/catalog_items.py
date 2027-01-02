from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException

from packages import catalog
from packages.local import db, once, owner
from packages.sitespec import Strict
from packages.visits import split


def ready():
    if split():
        raise HTTPException(501, "The catalog is unavailable in split DB test mode")


router = APIRouter(
    prefix="/v1/sites/{siteId}/catalog/items",
    dependencies=[Depends(owner), Depends(ready)],
    responses={501: {"description": "Catalog unavailable in split DB test mode"}},
)
SAVED = {
    409: {"description": "ITEM_LIMIT, SITE_IMAGE_LIMIT, SITE_IMAGE_STORAGE_LIMIT, SITE_IMAGE_UNAVAILABLE, "
                         "or the key was used for another item"},
    422: {"description": "Invalid request, or UNKNOWN_SITE_IMAGE"},
}


class Item(Strict):
    itemId: str
    name: str
    description: str
    price: int
    category: str | None
    image: str | None
    visible: bool
    createdAt: datetime


@router.get("", response_model=list[Item])
def items(siteId: str):
    """Every item, hidden ones too, the newest first."""
    with db(read_only=True) as conn:
        return catalog.items(conn, siteId)


@router.post("", status_code=201, response_model=Item, responses=SAVED)
def create(siteId: str, body: catalog.ItemInput, idempotency_key: str = Header(min_length=1, max_length=100)):
    with db() as conn:
        return once(conn, siteId, catalog.KIND, idempotency_key, body.model_dump(),
                    lambda _: catalog.save(conn, siteId, body))


@router.post("/{itemId}", response_model=Item, responses={404: {"description": "Unknown item"}, **SAVED})
def update(siteId: str, itemId: catalog.ItemID, body: catalog.ItemInput):
    """Replace every value of the item. Visitors see it at once."""
    with db() as conn:
        return catalog.save(conn, siteId, body, itemId)


@router.post("/{itemId}/remove", status_code=204)
def remove(siteId: str, itemId: catalog.ItemID):
    """Delete the item for good. Removing it again is also 204."""
    with db() as conn:
        catalog.remove(conn, siteId, itemId)
