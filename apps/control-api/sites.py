"""Owner-scoped management for sites and their drafts and public addresses."""

from os import getenv
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import Field, model_validator

from packages import domains, oauth, page_links, section_images, workspaces
from packages.local import db, get, once, owner, put
from packages.login import Founder, founder_session
from packages.sitespec import PHOTO_WORDS, WORDS, Page, SiteName, Strict

router = APIRouter(prefix="/v1/sites")
owned = APIRouter(prefix="/{siteId}", dependencies=[Depends(owner)])


class NewSite(Strict):
    name: SiteName


class Site(NewSite):
    siteId: str


class Addresses(Strict):
    primaryUrl: str | None = None
    primary: str | None
    slugs: list[str]


class Availability(Strict):
    available: bool
    reason: str | None = None


class AdditionalPage(Strict):
    pageId: page_links.LinkID | None = Field(default=None, exclude_if=lambda v: v is None)
    kind: page_links.Kind | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def identity(self):
        if (self.pageId is None) != (self.kind is None) or self.pageId == "home":
            raise ValueError("Set a non-home page id and kind together")
        return self

    path: str = Field(pattern=domains.LABEL)
    title: str = Field(min_length=1, max_length=80, pattern=r"^[^<>\x00-\x1f\x7f]+$")
    spec: Page


class Pages(Strict):
    pages: list[AdditionalPage] = Field(max_length=12)

    @model_validator(mode="after")
    def unique_paths(self):
        used = {"assets", "sections", "api", "static", "sites", "v1", "auth"}
        ids = [p.pageId for p in self.pages if p.pageId]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate page id")
        for page in self.pages:
            if page.path in used:
                raise ValueError("Reserved or duplicate page path")
            used.add(page.path)
        return self


class PageSave(Pages):
    version: int = Field(ge=0)


class DraftPages(PageSave):
    changed: bool
    linksEnabled: Literal[True] | None = None


def account(request: Request):
    user = founder_session(request)
    if not user:
        raise HTTPException(401, "Founder login required")
    if (
        request.headers.get("authorization")
        or len(workspaces.demo_sites(user.userId)) > 1
    ):
        raise HTTPException(403, "Site access denied")
    if oauth.real_login(True) and not workspaces.approved(user.userId):
        raise HTTPException(403, "Approved team members only")
    return user


Caller = Annotated[Founder, Depends(account)]


@router.get("", response_model=list[Site])
def list_sites(user: Caller):
    with db() as conn:
        return workspaces.site_list(conn, user.userId, user.siteId)


@router.post("", response_model=Site)
def create_site(
    user: Caller,
    body: NewSite,
    idempotency_key: str | None = Header(None, min_length=1),
):
    with db() as conn:

        def create(_):
            default = user.siteId or workspaces.assignment(conn, user.userId)
            return workspaces.create_workspace(conn, user.userId, default, body.name)

        if idempotency_key:
            return once(
                conn,
                user.userId,
                "create-site",
                idempotency_key,
                body.model_dump(),
                create,
            )
        return create(None)


@owned.get("/domains", response_model=Addresses)
def domains_for_site(siteId: str):
    with db() as conn:
        slugs = domains.addresses(conn, siteId)
        primary = slugs[0] if slugs else None
        return Addresses(slugs=slugs, primary=primary, primaryUrl=domains.url(primary) if primary else None)


@owned.get(
    "/domains/{slug}", response_model=Availability, response_model_exclude_none=True
)
def available(siteId: str, slug: str):
    with db() as conn:
        reason = domains.unavailable(conn, siteId, slug)
    if not reason and getenv("GRIGO_PUBLISH_STACK"):
        from packages import publish_assets

        try:
            if not publish_assets.available(siteId, slug):
                reason = "taken"
        except publish_assets.PublishError as exc:
            raise HTTPException(503, "DOMAIN_CHECK_FAILED") from exc
    return Availability(available=reason is None, reason=reason)


def current_pages(conn, site):
    return get(conn, site, "page-drafts", "current") or []


def page_version(conn, site):
    return get(conn, site, "page-version", "current") or 0


def check_version(conn, site, version):
    if version != page_version(conn, site):
        raise HTTPException(409, "PAGES_CHANGED")


def _keep_photo_text(old, accepted, key=""):
    """Freeze only text fields which become read-only outside a photo set."""
    if isinstance(old, dict) and isinstance(accepted, dict):
        return {k: _keep_photo_text(v, accepted.get(k), k) for k, v in old.items()}
    if isinstance(old, list) and isinstance(accepted, list) and len(old) == len(accepted):
        return [_keep_photo_text(a, b, key) for a, b in zip(old, accepted)]
    if key in PHOTO_WORDS - WORDS and isinstance(old, str) and isinstance(accepted, str):
        return accepted
    return old


def store_pages(conn, site, pages, *, published_home=None):
    trusted = page_links.originals(
        get(conn, site, "page-originals", "current") or {}, current_pages(conn, site),
    )
    originals = {
        page_links.key(item): page_links.original_for(item, trusted, item["spec"])
        for item in pages
    }
    if published_home is not None:
        # Rebase only the trusted frame. User-edited body fields never become
        # the baseline for the next edit merely because they were published.
        for item in pages:
            key = page_links.key(item)
            baseline = {**item, "spec": originals[key]}
            packed = page_links.compact(published_home, baseline)
            if packed.get("inheritsHome"):
                # Deleted body IDs must not force a different frame ID in the
                # trusted baseline. Preserve the original props of survivors.
                remaining = {b["id"]: b for b in item["spec"]["blocks"] if not page_links.framing(b)}
                blocks = [b for b in packed["spec"]["blocks"] if b["id"] in remaining]
                if originals[key].get("set") == "photo" and published_home.get("set") != "photo":
                    # These particular edits passed validation under the prior
                    # set. Do not grant future edits or trust new photo IDs.
                    blocks = [
                        {**b, "props": _keep_photo_text(b["props"], remaining[b["id"]]["props"])}
                        for b in blocks
                    ]
                packed["spec"]["blocks"] = blocks
            originals[key] = page_links.expand(published_home, packed)["spec"]
    put(conn, site, "page-originals", "current", originals)
    put(conn, site, "page-drafts", "current", pages)
    put(conn, site, "page-version", "current", page_version(conn, site) + 1)
    section_images.free_unused_pins(conn, site)


def checked_pages(conn, site, pages, *, keep=()):
    # Section properties may include destinations and image sources. Only
    # permit supported edits of sections generated for this specific workspace.
    draft = get(conn, site, "draft", "current") or {}
    current = current_pages(conn, site)
    # A legacy client must not clear or downgrade managed drafts during rollback.
    page_links.guard_write({}, current)
    originals = page_links.originals(get(conn, site, "page-originals", "current") or {}, current)
    result = []
    items = [page.model_dump(exclude_none=True) for page in pages]
    protected = section_images.selected(*(item["spec"] for item in items)).union(keep)
    for page, item in zip(pages, items, strict=True):
        spec = item["spec"]
        original = page_links.original_for(item, originals, draft.get("spec"))
        if spec["schemaVersion"] == 2 and (not original or not section_images.editable(conn, site, original, spec, keep=protected)):
            raise HTTPException(422, "unexpected section edit")
        result.append(item)
    page_links.guard_write({}, result)
    page_links.check_identity(current, result)
    return result


def released_pages(conn, site):
    active = get(conn, site, "active", "current") or {}
    return page_links.visible_pages(active.get("spec", {}), domains.published_pages(conn, site))


@owned.get("/pages", response_model=DraftPages, response_model_exclude_none=True)
def load_pages(siteId: str):
    with db() as conn:
        pages = current_pages(conn, siteId)
        return {
            "pages": pages,
            "version": page_version(conn, siteId),
            "changed": pages != released_pages(conn, siteId),
            "linksEnabled": page_links.enabled() or None,
        }


@owned.post("/pages", response_model=DraftPages, response_model_exclude_none=True)
def save_pages(siteId: str, body: PageSave):
    with db() as conn:
        pages = [page.model_dump(exclude_none=True) for page in body.pages]
        if pages != current_pages(conn, siteId):
            check_version(conn, siteId, body.version)
            pages = checked_pages(conn, siteId, body.pages)
            store_pages(conn, siteId, pages)
        return {
            "pages": pages,
            "version": page_version(conn, siteId),
            "changed": pages != released_pages(conn, siteId),
            "linksEnabled": page_links.enabled() or None,
        }


router.include_router(owned)
