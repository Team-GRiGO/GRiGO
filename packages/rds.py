"""Single-instance RDS backend. Migrations run before activating the service."""
import os
from contextlib import contextmanager

import psycopg


@contextmanager
def transaction(scope):
    if scope not in {"control", "runtime"}:
        raise RuntimeError("Unknown API role")
    host = os.environ["GRIGO_RDS_HOST"]
    if not host.endswith(".ap-northeast-2.rds.amazonaws.com"):
        raise RuntimeError("Expected Seoul RDS endpoint")
    with psycopg.connect(
        host=host, dbname="grigo_web", user="grigo_web_" + scope,
        password=os.environ["GRIGO_RDS_" + scope.upper() + "_PASSWORD"],
        sslmode="verify-full", sslrootcert="/etc/grigo/seoul.pem",
        connect_timeout=5, options="-c search_path=pg_catalog,grigo -c lock_timeout=6000 -c statement_timeout=12000",
    ) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (0x475249474F,))
        yield conn
