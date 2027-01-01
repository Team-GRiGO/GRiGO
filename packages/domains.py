"""Address ownership is committed with a release, never by a lookup."""

import re
from os import getenv

from fastapi import HTTPException

from packages.local import get, put

LABEL = r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
RESERVED = frozenset(
    "admin api app assets auth billing cdn class control dashboard dev docs edge "
    "email ftp help imap localhost login mail manage mx ns1 ns2 origin preview "
    "public runtime sandbox smtp staging static status studio support test www".split()
)


def resolve(conn, slug):
    return get(conn, "studio", "domain", slug)


def addresses(conn, site):
    return get(conn, site, "domains", "current") or []


def published_pages(conn, site):
    return get(conn, site, "published-pages", "current") or []


def unavailable(conn, site, slug):
    if not re.fullmatch(LABEL, slug) or slug.startswith("xn--"):
        return "invalid"
    if slug in RESERVED:
        return "reserved"
    if get(conn, "studio", "edge-reservation", slug) not in (None, site):
        return "taken"
    if resolve(conn, slug) not in (None, site):
        return "taken"
    if slug not in addresses(conn, site) and len(addresses(conn, site)) >= 5:
        return "limit"
    return None


def requested(conn, site, slug):
    slugs = addresses(conn, site)
    if slug is None:
        return slugs
    reason = unavailable(conn, site, slug)
    if reason:
        raise HTTPException(
            409 if reason == "taken" else 422, "DOMAIN_" + reason.upper()
        )
    return [slug, *(old for old in slugs if old != slug)]


def bind(conn, site, slugs):
    if slugs:
        put(conn, "studio", "domain", slugs[0], site)
        put(conn, site, "domains", "current", slugs)


def url(slug):
    suffix = getenv("GRIGO_PUBLISH_DOMAIN", "grigo.site")
    return f"https://{slug}.{suffix}/"
