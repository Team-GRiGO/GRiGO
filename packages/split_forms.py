"""Local split-DB trial. Intake uses only the delivered page and its runtime DB."""

from fastapi import HTTPException

from packages import forms
from packages.local import TestPostgresConnection
from packages.split_runtime import active_page, configured, session


def accepting(raw, site):
    row = raw.execute("SELECT is_open FROM grigo_forms.settings WHERE site=%s", (site,)).fetchone()
    return bool(row and row[0] and forms.enabled())


def switch(site, *, opened=None):
    with session(site, "forms", owner=True) as raw:
        if opened is not None:
            if opened and not forms.enabled():
                raise HTTPException(503, "Forms are not ready on this server")
            if opened:
                page = active_page(raw, site)
                if not page or not page["spec"].get("form"):
                    raise HTTPException(409, "Publish a page with a form first")
            raw.execute(
                "INSERT INTO grigo_forms.settings(site,is_open) VALUES(%s,%s) "
                "ON CONFLICT(site) DO UPDATE SET is_open=EXCLUDED.is_open",
                (site, opened),
            )
        return {"open": accepting(raw, site)}


def public_version(site, page):
    form = page["spec"].get("form")
    if not form or not configured("forms", owner=False):
        return None
    with session(site, "forms", owner=False) as raw:
        # A delivery between reading the page and checking its switch cannot mix generations.
        current = active_page(raw, site)
        if not current or current["releaseId"] != page["releaseId"] or current["spec"] != page["spec"]:
            raise HTTPException(503, "Publication changed while reading form")
        return forms.form_version(form) if accepting(raw, site) else None


def _records(raw):
    # Reuse the positional queries and notice transaction without creating shadow mock tables.
    raw.execute("SET LOCAL search_path = pg_catalog, grigo_forms, grigo_modules, pg_temp")
    return TestPostgresConnection(raw)


def submit(site, key, body, sender):
    with session(site, "forms", owner=False) as raw:
        return forms.receive(
            _records(raw), site, key, body, sender,
            page_for=lambda conn, tenant: active_page(conn.conn, tenant),
            open_for=lambda conn, tenant: accepting(conn.conn, tenant),
            limit_site=f"{raw.info.dbname}:{site}",
        )


def listing(site, before):
    with session(site, "forms", owner=True) as raw:
        return forms.listing(_records(raw), site, before)
