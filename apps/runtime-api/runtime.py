from typing import Literal
import os

from fastapi import HTTPException, Response
from fastapi.responses import JSONResponse

from packages.local import app_for, db, get
from packages.login import login_router
from packages.sitespec import B, ExistingPage, Landing, Strict

app = app_for("runtime")
app.include_router(login_router(founder=False))


class Public(Strict):
    siteId: str
    releaseId: str
    spec: Landing | ExistingPage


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
            active = get(c, siteId, "active", "current")
    if active:
        return active
    if siteId != B["siteId"]:
        raise HTTPException(404)
    return {"siteId": siteId, "releaseId": "v1", "spec": B["current"]}
