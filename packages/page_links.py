"""Optional, site-local page links. Never accept an address from a button."""

import os
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

LinkID = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")]
Kind = Literal["article", "list", "detail", "feature"]
LABEL = r"^[^<>\x00-\x1f\x7f]+$"


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SectionTarget(Closed):
    kind: Literal["section"]
    sectionId: LinkID


class PageTarget(Closed):
    kind: Literal["page"]
    pageId: LinkID


class DetailTarget(Closed):
    kind: Literal["item"]
    pageId: LinkID
    itemId: LinkID


class FeatureTarget(Closed):
    kind: Literal["feature"]
    feature: Literal["apply", "booking"]


class SiteButton(Closed):
    id: LinkID
    label: str = Field(min_length=1, max_length=60, pattern=LABEL)
    target: Annotated[SectionTarget | PageTarget | DetailTarget | FeatureTarget, Field(discriminator="kind")]


class PublicItem(Closed):
    id: LinkID
    name: str = Field(min_length=1, max_length=100, pattern=LABEL)
    price: int = Field(strict=True, ge=0, le=99999999999)
    # An asset ID, never an arbitrary customer URL.
    image: str | None = Field(default=None, pattern=r"^asset_[A-Za-z0-9_-]{1,96}$")


def unique_buttons(page):
    ids = [button.id for button in page.links or ()]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate button id")


def enabled():
    return os.getenv("GRIGO_PAGE_LINKS") == "1" and os.getenv("GRIGO_SPLIT_DB_TEST") != "1"


def guard_write(home, pages=()):
    if not enabled() and (home.get("links") is not None or managed(pages)
                          or any(p["spec"].get("links") is not None for p in pages)):
        raise HTTPException(409, "PAGE_LINKS_NOT_ENABLED")


def managed(pages):
    return any(p.get("pageId") for p in pages)


def key(page):
    # Colons cannot occur in a legacy path. Keep old originals readable.
    return "id:" + page["pageId"] if page.get("pageId") else page["path"]


def originals(saved, current):
    # Preserve the trusted baseline across path changes. An id cannot take
    # over an unrelated baseline, including a path formerly held by another id.
    result = {}
    for page in current:
        result[key(page)] = saved.get(key(page), page["spec"])
    return result


def original_for(page, trusted, draft):
    previous = trusted.get(key(page))
    if previous is None and page.get("pageId"):
        previous = trusted.get(page["path"])  # first opt-in of a legacy page
    return draft if previous is None else previous


def check_identity(before, after):
    ids = {p["path"]: p["pageId"] for p in before if p.get("pageId")}
    moved = {p["pageId"] for p in after if p.get("pageId")}
    for page in after:
        prior = ids.get(page["path"])
        if prior and page.get("pageId") != prior and prior not in moved:
            raise HTTPException(422, "PAGE_ID_CHANGED")


# These values and the frame are stored on the home page only in a release.
# Legacy #219 pages retain their exact bytes and their historical hash.
APPEARANCE = ("siteName", "theme", "tone", "font", "brandColor", "fill", "space", "set")


def framing(block):
    return block["type"].startswith(("SiteHeader", "SiteFooter"))


def shared_frame(home, body):
    """Keep body IDs stable across home regeneration. Match sharedFrame in Studio."""
    taken = {b["id"] for b in body}
    frame = [b for b in home["blocks"] if framing(b)]
    reserved = taken | {b["id"] for b in frame}
    number = 0
    for index, block in enumerate(frame):
        if block["id"] not in taken:
            continue
        number += 1
        while f"shared_{number}" in reserved:
            number += 1
        frame[index] = {**block, "id": f"shared_{number}"}
    return frame


def compact(home, page):
    if not page.get("pageId") or page.get("inheritsHome"):
        return page
    spec = page["spec"]
    if spec["schemaVersion"] != 2 or home["schemaVersion"] != 2:
        return page
    content = {k: v for k, v in spec.items() if k not in APPEARANCE}
    content["blocks"] = [b for b in spec["blocks"] if not framing(b)]
    if content.get("links"):
        # A shortcut to the old footer follows the new footer. A shortcut to a
        # body section with the same number as the new footer stays on the body.
        frame = shared_frame(home, content["blocks"])
        moves = {}
        for prefix in ("SiteHeader", "SiteFooter"):
            old = (b["id"] for b in spec["blocks"] if b["type"].startswith(prefix))
            new = (b["id"] for b in frame if b["type"].startswith(prefix))
            moves.update(zip(old, new))
        links = []
        for link in content["links"]:
            target = link["target"]
            if target["kind"] == "section" and target["sectionId"] in moves:
                link = {**link, "target": {**target, "sectionId": moves[target["sectionId"]]}}
            links.append(link)
        content["links"] = links
    return {**page, "spec": content, "inheritsHome": True}


def expand(home, page):
    result = {k: v for k, v in page.items() if k not in ("inheritsHome", "entries")}
    if not page.get("inheritsHome"):
        return result
    body = result["spec"]
    frame = shared_frame(home, body["blocks"])
    header = [b for b in frame if b["type"].startswith("SiteHeader")]
    footer = [b for b in frame if b["type"].startswith("SiteFooter")]
    result["spec"] = {
        **body, **{k: home[k] for k in APPEARANCE if k in home},
        "blocks": [*header, *body["blocks"], *footer],
    }
    return result


def visible_pages(home, pages):
    return [expand(home, page) for page in pages]


def visible_items(pages):
    return [entry for page in pages for entry in page.get("entries", [])]


def live_entries(conn, site, page):
    """The items published with a detail page, as they are now. Hidden and removed ones are left out."""
    from packages.section_images import catalog_rows

    entries = page.get("entries")
    shown = dict(catalog_rows(conn, site, shown=True)) if entries else {}
    return [entry_of(e["id"], shown[e["id"]]) for e in entries or () if e["id"] in shown]


class LinkUnavailable(HTTPException):
    """A release cannot use a stale or unsupported link target."""

    def __init__(self, detail: str):
        super().__init__(422, detail)


def entry_of(item_id, item):
    return {"id": item_id, **{k: item[k] for k in ("name", "price", "image") if item[k] is not None}}


def catalog_item(conn, site, item_id):
    """Name, price and photo come from the site's catalog, never from a link. None when visitors may not see it."""
    from packages import catalog

    item = catalog.shown_item(conn, site, item_id)
    return item and entry_of(item_id, item)


def prepare(conn, site, home, pages, *, restore=False, recovery=False, reopening=False):
    """Resolve links before recording a request. No DB changes on rejection."""
    from packages import booking, forms
    from packages.sitespec import PAGE

    if not (managed(pages) or home.get("links") or any(p["spec"].get("links") for p in pages)):
        return pages
    by_id = {p["pageId"]: p for p in pages if p.get("pageId")}
    if sum(p.get("kind") == "detail" for p in pages) > 1:
        raise LinkUnavailable("DUPLICATE_DETAIL_TEMPLATE")
    # Owner publication still requires an open feature. An operator repairing
    # a broken release, or reopening a stopped site, must not reopen intake.
    # In both cases the archived form and the delivery capabilities still apply.
    closed_ok = restore and recovery
    output = [compact(home, p) for p in pages]
    entries = {}
    for spec in [home, *(p["spec"] for p in visible_pages(home, output))]:
        try:
            PAGE.validate_python(spec)
        except ValidationError:
            raise LinkUnavailable("INCOMPATIBLE_PAGE_LAYOUT") from None
        sections = {b["id"] for b in spec["blocks"]}
        for link in spec.get("links") or ():
            target = link["target"]
            kind = target["kind"]
            if kind == "section":
                if target["sectionId"] not in sections:
                    raise LinkUnavailable("SECTION_NOT_FOUND")
            elif kind == "page":
                destination = by_id.get(target["pageId"])
                if (target["pageId"] != "home" and not destination) or (
                    destination and destination["kind"] == "detail"
                ):
                    raise LinkUnavailable("PAGE_NOT_FOUND")
            elif kind == "item":
                destination = by_id.get(target["pageId"])
                if not destination or destination["kind"] != "detail":
                    raise LinkUnavailable("DETAIL_NOT_FOUND")
                # A static release carries its items to the CDN, where hiding one could not reach them.
                if os.getenv("GRIGO_PUBLISH_STACK"):
                    raise LinkUnavailable("ITEM_CATALOG_UNAVAILABLE")
                item = target["itemId"]
                if item not in entries:
                    entries[item] = catalog_item(conn, site, item)
                    # The same release comes back, and live_entries leaves out what was hidden meanwhile.
                    if not entries[item] and not reopening:
                        raise LinkUnavailable("ITEM_NOT_FOUND")
            elif kind == "feature":
                if target["feature"] == "apply":
                    enabled = home.get("form") and (closed_ok or forms.accepting(conn, site))
                else:
                    enabled = not os.getenv("GRIGO_PUBLISH_STACK") and (closed_ok or booking.accepting(conn, site))
                if not enabled:
                    raise LinkUnavailable("FEATURE_UNAVAILABLE")
    if entries and not restore:
        output = [
            {**p, "entries": list(entries.values())} if p.get("kind") == "detail" else p
            for p in output
        ]
    if restore and {i["id"] for i in visible_items(output)} != set(entries):
        raise LinkUnavailable("ITEM_SNAPSHOT_MISMATCH")
    return output
