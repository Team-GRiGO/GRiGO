"""Only the visitor's local runtime database is consulted to resolve a route."""

from fastapi import HTTPException

from packages.domains import invalid_slug
from packages.split_runtime import baseline, configured, session


def enabled():
    return configured("delivery", owner=False)


def page(*, slug=None, site=None):
    if not enabled():
        raise HTTPException(503, "Split page delivery is not configured")
    if slug is not None and invalid_slug(slug):
        raise HTTPException(404)
    with session("host:" + slug if slug is not None else site, "delivery", owner=False) as raw:
        if slug is not None:
            address = raw.execute(
                "SELECT site_id FROM grigo_delivery.addresses WHERE slug=%s", (slug,),
            ).fetchone()
            if not address:
                raise HTTPException(404)
            site = address[0]
            raw.execute("SELECT set_config('grigo.tenant_id', %s, true)", (site,))
            raw.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (site,))
        row = raw.execute(
            "SELECT closed, release_id, spec, pages FROM grigo_delivery.public_page WHERE site_id=%s", (site,),
        ).fetchone()
    if not row:
        if slug is None and (demo := baseline(site)):
            return demo, []
        raise HTTPException(404)
    if row[0]:
        return None
    return {"siteId": site, "releaseId": row[1], "spec": row[2]}, row[3]
