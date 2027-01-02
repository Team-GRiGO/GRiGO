from fastapi import APIRouter, Depends, HTTPException

from packages import orders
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
    with db() as conn:
        return {"open": accepting(conn, siteId)}


@router.post(
    "/customers",
    response_model=LoginSwitch,
    responses={
        403: {"description": "Not your site, or the demo site, which stays open"},
        409: {"description": "BOOKING_NEEDS_LOGIN: booking is open or someone holds a seat in a later session. "
                             "ORDERS_NEED_LOGIN: ordering is open or an order is waiting"},
        501: {"description": "Visitor login cannot be switched in split DB test mode"},
        503: {"description": "This server may not take visitor logins yet"},
    },
)
def update_customers(siteId: str, body: LoginSwitch):
    """Open or close visitor login at once. Closed visitors count as signed out; members are kept."""
    if split():
        raise HTTPException(501, "Visitor login cannot be switched in split DB test mode")
    if siteId == DEMO:
        raise HTTPException(403, "The demo site stays open")
    if body.open and not enabled():
        raise HTTPException(503, "Visitor login is not ready on this server")
    with booking_store() as conn:
        # Without login nobody could see or cancel what they booked.
        if not body.open and needs_login(conn, siteId):
            raise HTTPException(409, "BOOKING_NEEDS_LOGIN")
        if not body.open and orders.needs_login(conn, siteId):
            raise HTTPException(409, "ORDERS_NEED_LOGIN")
        set_open(conn, siteId, body.open)
    return body
