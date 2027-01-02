"""Loopback development only. No production identity or secrets."""

import hashlib
import ipaddress
import json
import os
import sqlite3
from contextlib import contextmanager
from typing import Annotated
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from packages.cutover import storage_mode
from packages.sitespec import ROOT, B

load_dotenv(ROOT / ".env")
CANDIDATE_HASH = hashlib.sha256(
    json.dumps(B["candidate"], sort_keys=True).encode()
).hexdigest()
tokens = HTTPBearer(auto_error=False)


def trial_available(flag: str, module: str) -> bool:
    """The backend-only bundle deliberately omits the local rehearsals."""
    from importlib.util import find_spec

    if os.getenv(flag) != "1" or find_spec("packages.trial_environment") is None:
        return False
    from packages.trial_environment import enabled

    return enabled(flag) and find_spec(module) is not None


def owner(
    siteId: str,
    request: Request,
    auth: Annotated[HTTPAuthorizationCredentials | None, Depends(tokens)],
):
    from packages.login import founder_session
    from packages.oauth import real_login
    from packages.workspaces import approved

    real = real_login(True)
    if auth and not real:
        if {"dev-a": "founder-a", "dev-b": "founder-b"}.get(auth.credentials) != siteId:
            raise HTTPException(403, "wrong site")
        return
    founder = founder_session(request)
    if not founder:
        raise HTTPException(401, "Founder login required")
    if real and not approved(founder.userId):
        raise HTTPException(403, "Approved team members only")
    if not auth and founder.siteId:
        if founder.siteId == siteId:
            return founder
        with db() as conn:
            if get(conn, founder.userId, "owned-site", siteId):
                return founder
    raise HTTPException(403, "Site access denied")


def app_for(name):
    app = FastAPI(title=f"GRiGO {name} · LOCAL MOCK", version="0.3.0")
    origins = ["http://127.0.0.1:3000", "http://127.0.0.1:3001"]
    if name == "runtime" and os.getenv("GRIGO_AUTH_MODE") == "oauth":
        origins = [os.getenv("GRIGO_PUBLIC_ORIGIN", "").rstrip("/")]
    if name == "control" and os.getenv("GRIGO_FOUNDER_AUTH_MODE") == "oauth":
        origins = [os.getenv("GRIGO_STUDIO_ORIGIN", "").rstrip("/")]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Idempotency-Key", "Content-Type", "X-GRIGO-Background"],
    )

    @app.get("/health")
    def health():
        return {"mode": "mock", "service": name}

    return app


@contextmanager
def db(scope="control", wait=None, *, read_only=False, publish_lane=None, site=None):
    """The public role needs the site it serves. RDS hides visitor data of every other site."""
    storage = storage_mode()
    if os.getenv("GRIGO_SPLIT_DB_TEST") == "1" and storage != "postgres-test":
        raise RuntimeError("Split test mode requires local PostgreSQL")
    if storage == "postgres-test":
        with postgres_test_db(scope, wait, read_only=read_only) as conn:
            yield conn
        return
    if storage == "rds":
        from psycopg_pool import PoolTimeout, TooManyRequests

        from packages.rds import InitialLockTimeout, transaction

        options = {"publish_lane": publish_lane} if publish_lane else {}
        if site is not None:
            options["site"] = site
        try:
            with transaction(scope, wait, read_only=read_only, **options) as raw:
                yield PostgresConnection(raw)
        except (PoolTimeout, TooManyRequests, InitialLockTimeout):
            raise HTTPException(503, "DATABASE_BUSY", headers={"Retry-After": "1"}) from None
        return
    if storage != "sqlite":
        raise RuntimeError("Invalid GRIGO_STORAGE")
    path = ROOT / os.getenv("GRIGO_DATA", ".local-data")
    path.mkdir(exist_ok=True, parents=True)
    timeout = 30 if os.getenv("GRIGO_PUBLISH_STACK") else 5
    if wait is not None:
        timeout = wait
    conn = sqlite3.connect(path / "mock.sqlite", timeout=timeout)
    try:
        with conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS records (site TEXT,kind TEXT,id TEXT,data TEXT,PRIMARY KEY(site,kind,id))"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS records_kind ON records(kind)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS records_daily ON records(id) WHERE kind='daily-job-count'"
            )
            if read_only:
                # A consistent overview needs no reserved SQLite writer lock.
                conn.execute("PRAGMA query_only = ON")
                conn.execute("BEGIN")
            else:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
    finally:
        conn.close()


def publication_db(*, journal=False):
    """Reserve separate capacity for the short, nested CloudFront journal writes."""
    if os.getenv("GRIGO_STORAGE") == "rds" and os.getenv("GRIGO_PUBLISH_STACK"):
        return db(wait=30, publish_lane="journal" if journal else "publisher")
    return db()


class PostgresConnection:
    """Translate positional placeholders in the shared record queries."""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, query, params=()):
        return self.conn.execute(query.replace("?", "%s"), params)


# Keep the split database adapters compatible while they migrate to the
# shared wrapper. Both names must select the same record/upsert behavior.
TestPostgresConnection = PostgresConnection


@contextmanager
def postgres_test_db(scope="control", wait=None, *, read_only=False):
    """Serialize mock transactions in a disposable loopback PostgreSQL instance.

    This preserves the SQLite mock's global write lock. It does not implement
    production tenant isolation, migrations, scalable locking, or RLS.
    """
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    if scope not in {"control", "runtime"}:
        raise RuntimeError("Invalid database scope")
    if os.getenv("GRIGO_SPLIT_DB_TEST") == "1":
        target = os.getenv("GRIGO_RUNTIME_TARGET", "live")
        if target not in {"live", "sandbox"}:
            raise RuntimeError("Invalid runtime target")
        variable = "GRIGO_TEST_CONTROL_URL" if scope == "control" else f"GRIGO_TEST_{target.upper()}_URL"
        try:
            configured = [conninfo_to_dict(os.getenv(name, "")) for name in
                          ("GRIGO_TEST_CONTROL_URL", "GRIGO_TEST_SANDBOX_URL", "GRIGO_TEST_LIVE_URL")]
            if len({item.get("dbname", "") for item in configured}) != 3 or any(not item.get("dbname") for item in configured):
                raise ValueError()
            for item in configured:
                host = item.get("host", "")
                try:
                    local = ipaddress.ip_address(host).is_loopback
                except ValueError:
                    local = host.lower() == "localhost"
                if not local or item.get("hostaddr") or item.get("service"):
                    raise ValueError()
        except (ValueError, psycopg.Error):
            raise RuntimeError("Split test requires three distinct loopback databases") from None
    else:
        variable = "GRIGO_TEST_POSTGRES_URL"
    dsn = os.getenv(variable, "")
    try:
        opts = conninfo_to_dict(dsn)
        host = opts.get("host", "")
        try:
            local = ipaddress.ip_address(host).is_loopback
        except ValueError:
            local = host.lower() == "localhost"
        if not local or opts.get("hostaddr") or opts.get("service"):
            raise ValueError()
    except (ValueError, psycopg.Error):
        raise RuntimeError("PostgreSQL test storage requires a loopback URL") from None
    with psycopg.connect(dsn, connect_timeout=5) as raw:
        # SQLite BEGIN IMMEDIATE serializes all mock transactions. Lock before
        # creating/reading rows so missing-row checks and once() stay atomic.
        if wait is not None:
            raw.execute(f"SET LOCAL lock_timeout = {int(wait * 1000)}")
        raw.execute("SELECT pg_advisory_xact_lock(%s)", (0x475249474F,))
        raw.execute(
            "CREATE TABLE IF NOT EXISTS records "
            "(site TEXT,kind TEXT,id TEXT,data TEXT,PRIMARY KEY(site,kind,id))"
        )
        raw.execute("CREATE INDEX IF NOT EXISTS records_kind ON records(kind)")
        if read_only:
            # The local PostgreSQL adapter also initializes the schema on
            # first use. Start a separate read snapshot after initialization.
            raw.commit()
            raw.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        yield PostgresConnection(raw)


def get(c, site, kind, key):
    row = c.execute(
        "SELECT data FROM records WHERE site=? AND kind=? AND id=?", (site, kind, key)
    ).fetchone()
    return json.loads(row[0]) if row else None


def put(c, site, kind, key, data):
    if isinstance(c, PostgresConnection):
        sql = ("INSERT INTO records VALUES(?,?,?,?) "
               "ON CONFLICT (site,kind,id) DO UPDATE SET data=EXCLUDED.data")
    else:
        sql = "INSERT OR REPLACE INTO records VALUES(?,?,?,?)"
    c.execute(sql, (site, kind, key, json.dumps(data)))


def blocked(c, site, target):
    """Whether operators stopped new "ai" or "publish" work here or on every site."""
    return any(get(c, scope, "control", target) for scope in (site, "*"))


def once(c, site, kind, key, body, create):
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    old = get(c, site, kind + "-key", key)
    if old:
        if old["digest"] != digest:
            raise HTTPException(409, "key reused")
        return old["result"]
    result = create(uuid4().hex)
    put(c, site, kind + "-key", key, {"digest": digest, "result": result})
    return result
