"""Single-instance RDS backend. Migrations run before activating the service."""
import os
import re
from contextlib import contextmanager
from threading import BoundedSemaphore

import psycopg

_ORIGIN_SLOTS = BoundedSemaphore(4)
SEOUL_CA = "/etc/pki/grigo/seoul.pem"


def lock(conn, wait=None):
    if wait is not None:
        # PostgreSQL interprets zero as unlimited. Keep short requests bounded.
        conn.execute("SELECT set_config('lock_timeout', %s, true)", (f"{max(1, int(wait * 1000))}ms",))
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (0x475249474F,))


def reacquire_after_switch(conn):
    """Allow finalization to wait for the writer even after the CDN accepted the switch."""
    conn.execute("SET LOCAL statement_timeout = '35s'")
    lock(conn, wait=30)
    # Do not extend these limits to the queries that follow or other requests.
    conn.execute("SET LOCAL lock_timeout TO DEFAULT")
    conn.execute("SET LOCAL statement_timeout TO DEFAULT")


def seoul_host():
    host = os.environ.get("GRIGO_RDS_HOST", "")
    if not re.fullmatch(r"[a-z0-9-]+[.][a-z0-9-]+[.]ap-northeast-2[.]rds[.]amazonaws[.]com", host):
        raise RuntimeError("Expected Seoul RDS endpoint")
    return host


def connection_settings(scope):
    if scope not in {"control", "runtime"}:
        raise RuntimeError("Unknown API role")
    return {
        "host": seoul_host(), "dbname": "grigo_web", "user": "grigo_web_" + scope,
        "password": os.environ["GRIGO_RDS_" + scope.upper() + "_PASSWORD"],
        "sslmode": "verify-full", "sslrootcert": SEOUL_CA,
    }


@contextmanager
def transaction(scope, wait=None, *, read_only=False):
    with psycopg.connect(
        **connection_settings(scope),
        connect_timeout=5, options="-c search_path=pg_catalog,grigo -c lock_timeout=6000 -c statement_timeout=12000",
    ) as conn:
        if read_only:
            # Admin lists use one consistent snapshot without queuing behind
            # publication. Let PostgreSQL reject writes on this connection.
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        else:
            lock(conn, wait)
        yield conn


@contextmanager
def origin_reader():
    """Bound unauthenticated CORS lookups without joining the writer queue."""
    if not _ORIGIN_SLOTS.acquire(blocking=False):
        raise TimeoutError("Origin lookup capacity reached")
    try:
        with psycopg.connect(
            **connection_settings("runtime"), connect_timeout=2,
            options=("-c search_path=pg_catalog,grigo -c default_transaction_read_only=on "
                     "-c lock_timeout=250 -c statement_timeout=750"),
        ) as conn:
            yield conn
    finally:
        _ORIGIN_SLOTS.release()
