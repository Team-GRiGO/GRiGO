"""Page directory for the authenticated founder's primary site."""
import json
from datetime import datetime, UTC
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import Field

from packages.local import db, get, once, owner, put
from packages.sitespec import B, ExistingPage, Landing, Strict
from releases import active_version, pending_request, publication_state

router = APIRouter(prefix="/v1/sites/{siteId}/pages", dependencies=[Depends(owner)])


class PageName(Strict):
    name: str = Field(min_length=1, max_length=60)


class Page(PageName):
    siteId: str
    status: Literal["never", "live", "unpublished"]
    releaseId: str | None
    publishing: bool
    hasDraft: bool
    preview: Landing | ExistingPage | None
    updatedAt: datetime | None
    reopenUntil: datetime | None


def summary(conn, site, name=None):
    state = publication_state(conn, site)
    active = get(conn, site, "active", "current")
    draft = get(conn, site, "draft", "current")
    spec = (active or draft or {}).get("spec")
    if not spec and site == B["siteId"]:
        spec = B["current"]
    if not name:
        name = next(
            (block["text"] for block in (spec or {}).get("blocks", [])
             if block["type"] == "heading" and block.get("text")),
            "내 사이트",
        )
    published = get(conn, site, "publication", "updatedAt")
    saved = draft and draft.get("savedAt")
    times = [datetime.fromisoformat(value) for value in (published, saved) if value]
    return Page(
        siteId=site, name=name[:60], status=state.status,
        releaseId=active_version(conn, site),
        preview=spec,
        updatedAt=max(times, default=None),
        reopenUntil=state.reopenUntil,
        publishing=bool(pending_request(conn, site)), hasDraft=bool(draft),
    )


def require_primary(site):
    if site not in ("founder-a", "founder-b"):
        raise HTTPException(403, "Primary site required")


@router.get("", response_model=list[Page], response_model_exclude_unset=True)
def pages(siteId: str):
    require_primary(siteId)
    with db() as conn:
        rows = conn.execute(
            "SELECT id,data FROM records WHERE site=? AND kind='page' ORDER BY id",
            (siteId,),
        ).fetchall()
        return [summary(conn, siteId)] + [
            summary(conn, site, json.loads(data)["name"]) for site, data in rows
        ]


@router.post("", response_model=Page, response_model_exclude_unset=True, status_code=201)
def create_page(siteId: str, body: PageName, idempotency_key: str = Header(min_length=1)):
    require_primary(siteId)
    with db() as conn:
        def create(key):
            site = f"{siteId}-{key}"
            put(conn, siteId, "page", site, body.model_dump())
            return summary(conn, site, body.name).model_dump(exclude_unset=True)

        return once(conn, siteId, "page-create", idempotency_key, body.model_dump(), create)
