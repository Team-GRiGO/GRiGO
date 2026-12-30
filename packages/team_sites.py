"""Issue one-use links on the Studio host: python -m packages.team_sites."""

from hashlib import sha256
from os import getenv
from secrets import token_urlsafe
from time import time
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


def assignment(conn, user):
    matches = demo_sites(user)
    if matches:
        # Never assign a personal site to a conflicting demo account.
        return matches[0] if len(matches) == 1 else None
    return get(conn, "studio", "personal-site", user)


def issue():
    token = token_urlsafe(32)
    key = sha256(token.encode()).hexdigest()
    with db() as conn:
        put(conn, "studio", "team-invite", key, {"expires": int(time()) + 86400})
    return token


def redeem(user, token):
    key = sha256(token.encode()).hexdigest()
    # db() serializes creation, invite consumption and simultaneous tab retries.
    with db() as conn:
        existing = assignment(conn, user)
        if existing:
            return existing
        if not user or demo_sites(user):
            raise HTTPException(403, "Unresolved founder assignment")
        invitation = get(conn, "studio", "team-invite", key)
        if not invitation or invitation["expires"] <= time():
            raise HTTPException(403, "Invalid or expired invitation")
        site = "founder-" + uuid4().hex
        put(conn, "studio", "personal-site", user, site)
        put(conn, "studio", "team-invite", key, None)
        return site


if __name__ == "__main__":
    from packages.oauth import origin

    studio = origin("GRIGO_STUDIO_ORIGIN")
    print(studio + "/#invite=" + issue())
