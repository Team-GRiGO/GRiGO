"""Address ownership is committed with a release, never by a lookup."""

import re
from os import getenv

from fastapi import HTTPException
from pydantic import Field, model_validator

from packages.local import get, put
from packages.sitespec import Page, Strict

LABEL = r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
RESERVED = frozenset({
    "admin", "api", "app", "assets", "auth", "billing", "cdn", "class", "control", "dashboard", "dev", "docs", "edge",
    "email", "ftp", "help", "imap", "localhost", "login", "mail", "manage", "mx", "ns1", "ns2", "origin", "preview",
    "public", "runtime", "sandbox", "smtp", "staging", "static", "status", "studio", "support", "test", "www",
})


class AdditionalPage(Strict):
    path: str = Field(pattern=LABEL)
    title: str = Field(min_length=1, max_length=80, pattern=r"^[^<>\x00-\x1f\x7f]+$")
    spec: Page


class Pages(Strict):
    pages: list[AdditionalPage] = Field(max_length=12)

    @model_validator(mode="after")
    def unique_paths(self):
        used = {"assets", "sections", "api", "static", "sites", "v1", "auth"}
        for page in self.pages:
            if page.path in used:
                raise ValueError("Reserved or duplicate page path")
            used.add(page.path)
        return self


def resolve(conn, slug):
    return get(conn, "studio", "domain", slug)


def addresses(conn, site):
    return get(conn, site, "domains", "current") or []


def published_pages(conn, site):
    return get(conn, site, "published-pages", "current") or []


def invalid_slug(slug):
    if not re.fullmatch(LABEL, slug) or slug.startswith("xn--"):
        return "invalid"
    if slug in RESERVED:
        return "reserved"
    return None


def unavailable(conn, site, slug):
    if reason := invalid_slug(slug):
        return reason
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
    default = "example.test" if getenv("GRIGO_SPLIT_DB_TEST") == "1" else "grigo.site"
    suffix = getenv("GRIGO_PUBLISH_DOMAIN", default)
    return f"https://{slug}.{suffix}/"
