"""Owner-scoped management for sites and their drafts and public addresses."""

from os import getenv
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import Field, model_validator

from packages import domains, workspaces, oauth, section_images
from packages.local import db, get, once, owner, put
from packages.login import Founder, founder_session
from packages.sitespec import Page, SiteName, Strict
from packages.stock_photos import check_page_changes, page_photo_errors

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
    path: str = Field(pattern=domains.LABEL)
    title: str = Field(min_length=1, max_length=80, pattern=r"^[^<>\x00-\x1f\x7f]+$")
    spec: Page


class Pages(Strict):
    pages: list[AdditionalPage] = Field(max_length=12)

    @model_validator(mode="after")
    def unique_paths(self):
        used = {"assets", "sections", "api", "static", "sites", "v1", "auth"}
        for page in self.pages:
            if page.path in used:
                raise ValueError("Reserved or duplicate page path")
            used.add(page.path)
        return self


class PageSave(Pages):
    version: int = Field(ge=0)


class DraftPages(PageSave):
    changed: bool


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


def store_pages(conn, site, pages):
    current = {item["path"]: item["spec"] for item in current_pages(conn, site)}
    originals = get(conn, site, "page-originals", "current") or {}
    originals = {
        item["path"]: originals.get(item["path"], current.get(item["path"], item["spec"]))
        for item in pages
    }
    put(conn, site, "page-originals", "current", originals)
    put(conn, site, "page-drafts", "current", pages)
    put(conn, site, "page-version", "current", page_version(conn, site) + 1)
    section_images.free_unused_pins(conn, site)


def checked_pages(conn, site, pages, *, keep=(), draft_version=None):
    # Section properties may include destinations and image sources. Only
    # permit supported edits of sections generated for this specific workspace.
    previous = current_pages(conn, site)
    items = [page.model_dump(exclude_none=True) for page in pages]
    private = draft_version is not None
    replay = private and items == previous
    # A lost response can be retried with the exact last write. No other
    # stale version can carry a photo from a previous batch into this one.
    if private and not (replay and draft_version + 1 == page_version(conn, site)):
        check_version(conn, site, draft_version)
    draft = get(conn, site, "draft", "current") or {}
    current = {item["path"]: item["spec"] for item in previous}
    originals = dict(current)
    originals.update(get(conn, site, "page-originals", "current") or {})
    protected = section_images.selected(*(item["spec"] for item in items)).union(keep)
    for item in items:
        spec = item["spec"]
        original = originals.get(item["path"]) or draft.get("spec")
        saved = current.get(item["path"]) if private else None
        with page_photo_errors(item):
            check_page_changes(saved, spec)
            if replay:  # Verify approval even on a retry, without changing upload pins.
                continue
            if spec["schemaVersion"] == 2 and (
                not original or not section_images.editable(
                    conn, site, original, spec, keep=protected, saved_draft=saved,
                )
            ):
                raise HTTPException(422, "unexpected section edit")
    return items


@owned.get("/pages", response_model=DraftPages, response_model_exclude_none=True)
def load_pages(siteId: str):
    with db() as conn:
        pages = current_pages(conn, siteId)
        return {
            "pages": pages,
            "version": page_version(conn, siteId),
            "changed": pages != domains.published_pages(conn, siteId),
        }


@owned.post("/pages", response_model=DraftPages, response_model_exclude_none=True)
def save_pages(siteId: str, body: PageSave):
    with db() as conn:
        pages = checked_pages(conn, siteId, body.pages, draft_version=body.version)
        if pages != current_pages(conn, siteId):
            store_pages(conn, siteId, pages)
        return {
            "pages": pages,
            "version": page_version(conn, siteId),
            "changed": pages != domains.published_pages(conn, siteId),
        }


router.include_router(owned)
