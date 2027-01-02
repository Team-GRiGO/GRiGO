"""The customers module: visitors of one site sign in. packages/login.py keeps the sessions."""

from fastapi import HTTPException

from packages import modules
from packages.sitespec import B
from packages.visits import live_page, split

MODULE = "customers"  # also its settings key and, in capitals, its GRIGO_ setting
# Had visitor login before this module. Always open: infra/ec2/deploy.sh stops a deploy when its login does not start.
DEMO = B["siteId"]


def enabled():
    return modules.enabled(MODULE)


def accepting(conn, site):
    if site != DEMO and split():
        from packages import split_customers

        return enabled() and split_customers.accepting(site)
    return site == DEMO or modules.accepting(conn, MODULE, site)


def set_open(conn, site, on):
    modules.set_open(conn, MODULE, site, on)


def admit(conn, site):
    """Refuse a login where there is no public page or the founder closed it."""
    if site != DEMO and split():
        from packages import split_customers

        if not enabled():
            raise HTTPException(403, "login is closed")
        return split_customers.admit(site)
    if site != DEMO and not live_page(conn, site):
        raise HTTPException(404, "no public page")
    if not accepting(conn, site):
        raise HTTPException(403, "login is closed")
