"""Test-only routes. Public clients only see the current location of a live page."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException

from packages import modules
from packages import trial_connections as service
from packages.local import db, owner, put
from packages.trial_environment import local_only
from packages.visits import live_page

trial = local_only("GRIGO_TRIAL_CONNECTIONS")
management = APIRouter(
    prefix="/v1/sites/{siteId}/trial-connections",
    dependencies=[Depends(trial), Depends(owner)],
)
visitor = APIRouter(
    prefix="/sites/{siteId}/trial-connections", dependencies=[Depends(trial)]
)


@management.get("")
def dashboard(siteId: str):
    with modules.store() as c:
        return service.dashboard(c, siteId)


@management.post("/challenge")
def challenge(siteId: str, body: service.Consent):
    with modules.store() as c:
        service.begin(c, siteId, body)
        return service.dashboard(c, siteId)


@management.post("/verify")
def verify(siteId: str, body: service.Proof):
    with modules.store() as c:
        service.approve(c, siteId, body)
        return service.dashboard(c, siteId)


@management.post("/disconnect")
def disconnect(siteId: str):
    with modules.store() as c:
        service.disconnect(c, siteId)
        return service.dashboard(c, siteId)


@management.post("/deliver")
def deliver(
    siteId: str,
    body: service.Delivery,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=100)],
):
    with modules.store() as c:
        service.dispatch(c, siteId, body, key)
        return service.dashboard(c, siteId)


@management.post("/address")
def address(siteId: str, body: service.MapSettings):
    with modules.store() as c:
        put(c, siteId, "trial-address", "current", body.model_dump())
        return service.dashboard(c, siteId)


@management.post("/metadata")
def metadata(siteId: str, body: service.Metadata):
    with modules.store() as c:
        service.save_metadata(c, siteId, body)
        return service.dashboard(c, siteId)


@management.post("/search")
def search(siteId: str, body: service.SearchChange):
    with modules.store() as c:
        service.search_action(c, siteId, body)
        return service.dashboard(c, siteId)


@visitor.get("/address")
def public_address(siteId: str):
    with db("runtime") as c:
        if not live_page(c, siteId):
            raise HTTPException(404)
        place = service.address(c, siteId)
        if not place:
            raise HTTPException(404)
        return {"address": place["address"], "showMap": place["state"] == "connected"}
