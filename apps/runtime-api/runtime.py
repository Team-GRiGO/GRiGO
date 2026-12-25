from fastapi import HTTPException, Response

from packages.local import app_for, db, get
from packages.login import login_router
from packages.sitespec import B, ExistingPage, Landing, Strict

app = app_for("runtime")
app.include_router(login_router(founder=False))


class Public(Strict):
    siteId: str
    releaseId: str
    spec: Landing | ExistingPage


@app.get("/sites/{siteId}", response_model=Public, response_model_exclude_none=True)
def public(siteId: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with db() as c:
        active = get(c, siteId, "active", "current")
    if active:
        return active
    if siteId != B["siteId"]:
        raise HTTPException(404)
    return {"siteId": siteId, "releaseId": "v1", "spec": B["current"]}
