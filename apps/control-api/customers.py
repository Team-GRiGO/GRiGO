from fastapi import APIRouter, Depends, HTTPException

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
    with db() as conn:
        set_open(conn, siteId, body.open)
    return body
