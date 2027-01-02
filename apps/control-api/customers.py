from fastapi import APIRouter, Depends, HTTPException

from packages.booking import booking_store, needs_login
from packages.customers import DEMO, accepting, enabled, set_open
from packages.local import db, owner
from packages.sitespec import Strict
from packages.visits import split

router = APIRouter(prefix="/v1/sites/{siteId}", dependencies=[Depends(owner)])


class LoginSwitch(Strict):
    open: bool


@router.get("/customers", response_model=LoginSwitch)
def customers(siteId: str):
    if split() and siteId != DEMO:
        from packages import split_customers

        return {"open": enabled() and split_customers.accepting(siteId, owner=True)}
    with db() as conn:
        return {"open": accepting(conn, siteId)}


@router.post(
    "/customers",
    response_model=LoginSwitch,
    responses={
        403: {"description": "Not your site, or the demo site, which stays open"},
        409: {"description": "BOOKING_NEEDS_LOGIN: booking is open or someone holds a seat in a later session"},
        501: {"description": "Split customer settings are not configured"},
        503: {"description": "This server may not take visitor logins yet"},
    },
)
def update_customers(siteId: str, body: LoginSwitch):
    """Open or close visitor login at once. Closed visitors count as signed out; members are kept."""
    if split():
        from packages.split_runtime import configured

        if not configured("customers", owner=True):
            raise HTTPException(501, "Split customer settings are not configured")
    if siteId == DEMO:
        raise HTTPException(403, "The demo site stays open")
    if body.open and not enabled():
        raise HTTPException(503, "Visitor login is not ready on this server")
    if split():
        from packages import split_customers

        split_customers.update(siteId, body.open)
        return body
    with booking_store() as conn:
        # Without login nobody could see or cancel what they booked.
        if not body.open and needs_login(conn, siteId):
            raise HTTPException(409, "BOOKING_NEEDS_LOGIN")
        set_open(conn, siteId, body.open)
    return body
