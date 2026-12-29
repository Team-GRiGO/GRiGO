from typing import Literal
import os

from fastapi import HTTPException, Response
from fastapi.responses import JSONResponse

from packages.local import app_for, db, get
from packages.login import login_router
from packages.sitespec import B, ExistingPage, Landing, Strict
from packages.visits import Event, collecting, live_page, record, split, visit_store

app = app_for("runtime")
app.include_router(login_router(founder=False))


class Public(Strict):
    siteId: str
    releaseId: str
    spec: Landing | ExistingPage
    # Whether the page may send events. Left out where they cannot be stored.
    collect: bool | None = None


class Maintenance(Strict):
    errorCode: Literal["SITE_UNPUBLISHED"] = "SITE_UNPUBLISHED"


@app.get(
    "/sites/{siteId}",
    response_model=Public,
    response_model_exclude_none=True,
    responses={503: {"model": Maintenance}, 404: {"description": "No public release"}},
)
def public(siteId: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with db("runtime") as c:
        if os.getenv("GRIGO_SPLIT_DB_TEST") == "1":
            target = os.getenv("GRIGO_RUNTIME_TARGET", "live")
            configured = c.execute("SELECT target FROM grigo_delivery.environment WHERE singleton=true").fetchone()
            if not configured or configured[0] != target:
                raise HTTPException(503, "Runtime environment mismatch")
            row = c.execute("SELECT release_id,spec FROM grigo_delivery.active WHERE site_id=? AND generation>0", (siteId,)).fetchone()
            active = {"siteId": siteId, "releaseId": row[0], "spec": row[1]} if row else None
        else:
            if get(c, siteId, "publication", "reopenUntil") is not None:
                return JSONResponse(
                    Maintenance().model_dump(),
                    status_code=503,
                    headers={"Cache-Control": "no-store"},
                )
            active = live_page(c, siteId)
            if active:
                active["collect"] = collecting(c, siteId)
    if active:
        return active
    if siteId != B["siteId"]:
        raise HTTPException(404)
    return {"siteId": siteId, "releaseId": "v1", "spec": B["current"]}


@app.post(
    "/sites/{siteId}/events",
    status_code=204,
    responses={
        403: {"description": "Collection is off"},
        404: {"description": "No public release"},
        409: {"description": "The page changed after this visitor opened it"},
        429: {"description": "Daily event limit reached"},
        501: {"description": "Events unavailable in split DB test mode"},
    },
)
def events(siteId: str, event: Event):
    """Store one visit, seen block or button click. The server sets the time."""
    if split():
        raise HTTPException(501, "Events are unavailable in split DB test mode")
    with visit_store("runtime") as c:
        record(c, siteId, event)
