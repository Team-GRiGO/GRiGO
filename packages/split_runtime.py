"""Local-only split DB adapter. Never use the schema bootstrap login for business rows."""

import ipaddress
import os
from contextlib import contextmanager

from fastapi import HTTPException

from packages.sitespec import B


def _target(purpose, owner):
    if purpose not in {"forms", "visits", "booking", "customers", "visibility", "images", "delivery"}:
        raise ValueError("Unknown split feature")
    env = "GRIGO_DELIVERY_TARGET" if owner else "GRIGO_RUNTIME_TARGET"
    target = os.getenv(env, "live")
    if target not in {"live", "sandbox"}:
        raise HTTPException(503, "Invalid database target")
    scope = "OWNER" if owner else "PUBLIC"
    return target, f"GRIGO_TEST_{purpose.upper()}_{scope}_{target.upper()}_URL"


def configured(purpose, *, owner):
    _, name = _target(purpose, owner)
    return bool(os.getenv(name))


def _endpoint(opts):
    host = opts.get("host", "")
    ip = ipaddress.ip_address("127.0.0.1" if host.lower() == "localhost" else host)
    if not ip.is_loopback or opts.get("hostaddr") or opts.get("service") or not opts.get("dbname"):
        raise ValueError("Expected an isolated local database")
    return str(ip), int(opts.get("port", "5432")), opts["dbname"]


@contextmanager
def session(site, purpose, *, owner):
    target, name = _target(purpose, owner)
    dsn = os.getenv(name)
    if not dsn:
        raise HTTPException(501, "Split database feature is not configured")
    if os.getenv("GRIGO_SPLIT_DB_TEST") != "1" or os.getenv("GRIGO_STORAGE") != "postgres-test":
        raise HTTPException(503, "Split database storage required")

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict

    try:
        try:
            expected = {
                key: _endpoint(conninfo_to_dict(os.getenv(f"GRIGO_TEST_{key.upper()}_URL", "")))
                for key in ("control", "sandbox", "live")
            }
            opts = conninfo_to_dict(dsn)
            host, port, database = _endpoint(opts)
            if (len({e[2] for e in expected.values()}) != 3 or (host, port, database) != expected[target]
                    or not opts.get("user") or opts.get("options") or not site):
                raise ValueError("Unexpected endpoint")
        except (ValueError, psycopg.Error):
            raise HTTPException(503, "Invalid split database settings") from None

        role = f"grigo_{purpose}_owner" if owner else f"grigo_{purpose}_public"
        # Pin the numeric origin as well as the port, even with PG* settings
        # inherited from a local shell. No schema initialization here.
        with psycopg.connect(dsn, hostaddr=host, port=port, connect_timeout=5, options="") as raw:
            raw.execute("SET LOCAL lock_timeout = '3s'")
            raw.execute("SET LOCAL statement_timeout = '8s'")
            raw.execute("SET LOCAL search_path = pg_catalog")
            raw.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
            identity = raw.execute(
                "SELECT current_database(), current_user, target FROM grigo_delivery.environment "
                "WHERE singleton AND NOT EXISTS (SELECT 1 FROM pg_roles "
                "WHERE rolname IN (current_user,session_user) AND (rolsuper OR rolbypassrls))"
            ).fetchone()
            if identity != (database, role, target):
                raise HTTPException(503, "Split database environment mismatch")
            raw.execute("SELECT set_config('grigo.tenant_id', %s, true)", (site,))
            raw.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (site,))
            yield raw
    except psycopg.Error:
        raise HTTPException(503, "Split database temporarily unavailable") from None


def baseline(site):
    """The built-in v1 is virtual until the first approved B delivery."""
    if site == B["siteId"]:
        return {"siteId": site, "releaseId": B["baseRelease"], "spec": B["current"]}
    return None


def active_page(raw, site):
    row = raw.execute(
        "SELECT release_id, spec, reopen_until FROM grigo_delivery.active "
        "WHERE site_id=%s AND (generation>0 OR reopen_until IS NOT NULL)",
        (site,),
    ).fetchone()
    if not row:
        return baseline(site)
    if row[2] is not None:
        return None
    return {"siteId": site, "releaseId": row[0], "spec": row[1]}
