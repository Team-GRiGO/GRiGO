"""The catalog module: the products or services of one site, and how visitors search them.

Changes show at once, without publishing again. Orders (#207) must copy the name and price they sold at.
"""

from datetime import UTC, datetime
from typing import Annotated, Literal
from unicodedata import normalize
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, StringConstraints

from packages import section_images
from packages.forms import stamp
from packages.local import get, put
from packages.sitespec import Strict, plain
from packages.visits import live_page

KIND = section_images.CATALOG
# shortcut: a search reads every shown item of the site. Move them to a table with indexes before raising this.
MOST = 200
PAGE_SIZE = 24
MAX_PRICE = 99_999_999_999
ItemID = Annotated[str, StringConstraints(pattern=r"^item_[0-9a-f]{32}$")]
Order = Literal["new", "priceAsc", "priceDesc", "name"]


class ItemInput(Strict):
    name: plain(100)
    # Line breaks and tabs are fine, other control characters are not.
    description: Annotated[str, StringConstraints(
        strip_whitespace=True, max_length=1000, pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f]*$")] = ""
    # Won, tax included.
    price: int = Field(strict=True, ge=0, le=MAX_PRICE)
    category: plain(30) | None = None
    # A photo this site uploaded through POST files.
    image: Annotated[str, StringConstraints(pattern=r"^asset_upload_[0-9a-f]{32}$")] | None = None
    # False hides it from lists, search and its own address.
    visible: bool = True


def items(conn, site, shown=False):
    """The newest first."""
    found = [{"itemId": key, **data} for key, data in section_images.catalog_rows(conn, site, shown)]
    return sorted(found, key=lambda i: (i["createdAt"], i["itemId"]), reverse=True)


def showing(conn, site):
    return bool(conn.execute(
        "SELECT 1 FROM records WHERE site=? AND kind=? AND data LIKE ? LIMIT 1", (site, KIND, section_images.SHOWN)
    ).fetchone())


def shown_item(conn, site, item):
    data = get(conn, site, KIND, item)
    return {"itemId": item, **data} if data and data["visible"] else None


def save(conn, site, body, item=None):
    """Create an item, or replace every value of the one named."""
    old = get(conn, site, KIND, item) if item else None
    if item and not old:
        raise HTTPException(404, "unknown item")
    if not old and len(section_images.catalog_rows(conn, site)) >= MOST:
        raise HTTPException(409, "ITEM_LIMIT")
    if body.image:
        section_images.keep_photo(conn, site, body.image)
    item = item or "item_" + uuid4().hex
    data = {**body.model_dump(), "createdAt": old["createdAt"] if old else stamp(datetime.now(UTC))}
    put(conn, site, KIND, item, data)
    return {"itemId": item, **data}


def remove(conn, site, item):
    """Removing it again is fine, so a lost answer can be retried."""
    conn.execute("DELETE FROM records WHERE site=? AND kind=? AND id=?", (site, KIND, item))


def folded(text):
    # The same Korean letters may arrive whole or split into parts.
    return normalize("NFC", text).casefold()


def search(conn, site, *, q="", category=None, low=None, high=None, order="new", offset=0):
    """All conditions together. Every word of q must be in the name, description or category."""
    if not live_page(conn, site):
        raise HTTPException(404, "no public page")
    every = items(conn, site, shown=True)
    words = folded(q).split()
    found = [
        i for i in every
        if (category is None or i["category"] == category)
        and (low is None or i["price"] >= low)
        and (high is None or i["price"] <= high)
        and all(w in folded(f"{i['name']}\n{i['description']}\n{i['category'] or ''}") for w in words)
    ]
    if order == "name":
        found.sort(key=lambda i: folded(i["name"]))
    elif order != "new":
        # Equal prices keep the newest first.
        found.sort(key=lambda i: i["price"] if order == "priceAsc" else -i["price"])
    end = offset + PAGE_SIZE
    return {
        "items": found[offset:end],
        "total": len(found),
        "next": end if end < len(found) else None,
        # Of all shown items, so the visitor can switch from a category with no results.
        "categories": sorted({i["category"] for i in every if i["category"]}),
    }


def detail(conn, site, item):
    found = live_page(conn, site) and shown_item(conn, site, item)
    if not found:
        raise HTTPException(404, "unknown item")
    return found
