"""Which private workspace (siteId) an OAuth founder owns. It goes public on the first release."""

import json
from os import getenv
from uuid import uuid4

from fastapi import HTTPException

from packages.local import db, get, put


def demo_sites(user):
    return [
        "founder-" + slot.lower()
        for slot in ("A", "B")
        if user
        in {
            item.strip()
            for item in getenv(f"GRIGO_FOUNDER_{slot}_USER_ID", "").split(",")
            if item.strip()
        }
    ]


def approved(user):
    """Temporary: with GRIGO_TEAM_USER_IDS set, even to nothing, only the team may use the management API."""
    team = getenv("GRIGO_TEAM_USER_IDS")
    return team is None or user in {i.strip() for i in team.split(",") if i.strip()} or bool(demo_sites(user))


def assignment(conn, user):
    matches = demo_sites(user)
    if matches:
        # Never assign a personal site to a conflicting demo account.
        return matches[0] if len(matches) == 1 else None
    return get(conn, "studio", "personal-site", user)


def ensure(user):
    """Return the user's workspace, creating it on first use."""
    # db() serializes writers, so retries and simultaneous tabs get the same site.
    with db() as conn:
        site = assignment(conn, user)
        if not site:
            if demo_sites(user):
                raise HTTPException(403, "Unresolved founder assignment")
            site = "founder-" + uuid4().hex
            put(conn, "studio", "personal-site", user, site)
        return site


def personal_sites(conn):
    rows = conn.execute(
        "SELECT data FROM records WHERE site='studio' AND kind='personal-site' ORDER BY id"
    ).fetchall()
    return [json.loads(data) for (data,) in rows]
