"""Single-instance RDS backend. Migrations run before activating the service."""
import os
import re
from contextlib import contextmanager

import psycopg


def lock(conn, wait=None):
    if wait is not None:
        # PostgreSQL interprets zero as unlimited. Keep short requests bounded.
        conn.execute("SELECT set_config('lock_timeout', %s, true)", (f"{max(1, int(wait * 1000))}ms",))
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (0x475249474F,))


def seoul_host():
    host = os.environ.get("GRIGO_RDS_HOST", "")
    if not re.fullmatch(r"[a-z0-9-]+[.][a-z0-9-]+[.]ap-northeast-2[.]rds[.]amazonaws[.]com", host):
        raise RuntimeError("Expected Seoul RDS endpoint")
    return host


@contextmanager
def transaction(scope, wait=None):
    if scope not in {"control", "runtime"}:
        raise RuntimeError("Unknown API role")
    host = seoul_host()
    with psycopg.connect(
        host=host, dbname="grigo_web", user="grigo_web_" + scope,
        password=os.environ["GRIGO_RDS_" + scope.upper() + "_PASSWORD"],
        sslmode="verify-full", sslrootcert="/etc/grigo/seoul.pem",
        connect_timeout=5, options="-c search_path=pg_catalog,grigo -c lock_timeout=6000 -c statement_timeout=12000",
    ) as conn:
        lock(conn, wait)
        yield conn
