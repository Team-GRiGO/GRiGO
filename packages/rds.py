"""Single-instance RDS backend. Migrations run before activating the service."""
import atexit
import math
import os
import re
from contextlib import contextmanager
from threading import BoundedSemaphore, Lock
from time import monotonic

from psycopg.errors import LockNotAvailable
from psycopg_pool import ConnectionPool, PoolTimeout

_ORIGIN_SLOTS = BoundedSemaphore(4)
_POOLS = {}
_POOL_LOCK = Lock()
SEOUL_CA = "/etc/pki/grigo/seoul.pem"


class InitialLockTimeout(TimeoutError):
    """The caller has not run any statements or triggered an external change."""


def lock(conn, wait=None):
    if wait is not None:
        # PostgreSQL interprets zero as unlimited. Keep short requests bounded.
        conn.execute("SELECT set_config('lock_timeout', %s, true)", (f"{max(1, math.ceil(wait * 1000))}ms",))
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (0x475249474F,))


def reacquire_after_switch(conn, wait=30):
    """Allow finalization to wait for the writer even after the CDN accepted the switch."""
    conn.execute("SET LOCAL statement_timeout = '35s'")
    lock(conn, wait=wait)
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


def close_pools():
    with _POOL_LOCK:
        current = list(_POOLS.values())
        _POOLS.clear()
    for _, pool in current:
        pool.close()


atexit.register(close_pools)


def _reset(conn):
    # Roles have their own pools. Clear request-specific session settings and
    # temporary objects too. DISCARD ALL must run outside a transaction.
    conn.autocommit = True
    try:
        conn.execute("DISCARD ALL")
    finally:
        conn.autocommit = False


def _remaining(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise PoolTimeout("Database wait budget exhausted")
    return remaining


def _borrow(lane, *, deadline=None, **settings):
    # No sockets before a worker first needs the given role. A distinct pool
    # keeps public reads and preflights out of the writer queue.
    if not _POOL_LOCK.acquire(timeout=-1 if deadline is None else _remaining(deadline)):
        raise PoolTimeout("Database pool setup busy")
    try:
        old, pool = _POOLS.get(lane, (None, None))
        if settings != old:
            if pool is not None:
                pool.close(timeout=5 if deadline is None else min(_remaining(deadline), 5))
            pool = ConnectionPool(
                name="grigo-" + lane,
                kwargs={**settings, "prepare_threshold": None},
                min_size=0, max_size=2 if lane == "journal" else 4, max_waiting=48, max_idle=60,
                max_lifetime=600, reconnect_timeout=10, num_workers=2,
                reset=_reset, check=ConnectionPool.check_connection, open=False,
            )
            pool.open()
            _POOLS[lane] = settings, pool
    finally:
        _POOL_LOCK.release()
    timeout = {"origin": 2.5, "publisher": 30, "journal": 30}.get(lane, 6)
    if deadline is not None:
        timeout = min(timeout, _remaining(deadline))
    return pool.connection(timeout=timeout)


@contextmanager
def transaction(scope, wait=None, *, read_only=False, publish_lane=None, site=None):
    if publish_lane is not None and (
        scope != "control" or read_only or publish_lane not in {"publisher", "journal"}
    ):
        raise ValueError("Only control writes may use publication connections")
    lane = publish_lane or scope + ("-reader" if read_only else "")
    # One deadline for checkout and the writer lock, including cold pool startup.
    deadline = None if wait is None else monotonic() + max(0.001, wait)
    with _borrow(
        lane, deadline=deadline, **connection_settings(scope),
        connect_timeout=5, options="-c search_path=pg_catalog,grigo -c lock_timeout=6000 -c statement_timeout=12000",
    ) as conn:
        remaining = None if deadline is None else _remaining(deadline)
        if read_only:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        else:
            try:
                if wait == 30:
                    reacquire_after_switch(conn, remaining)
                else:
                    lock(conn, remaining)
            except LockNotAvailable:
                # Never catch this across yield. A subsequent lock failure may
                # follow a committed reservation or an acknowledged CDN switch.
                raise InitialLockTimeout("Writer unavailable") from None
        if site is not None:
            # Read by infra/postgres/web_sites.sql. Ends with this transaction.
            _, limited = conn.execute(
                "SELECT set_config('grigo.tenant_id', %s, true), row_security_active('grigo.submissions')", (site,)
            ).fetchone()
            if scope == "runtime" and not limited:
                raise RuntimeError("Apply infra/postgres/web_sites.sql before serving visitors")
        yield conn


@contextmanager
def origin_reader():
    """Bound unauthenticated CORS lookups without joining the writer queue."""
    if not _ORIGIN_SLOTS.acquire(timeout=0.5):
        raise TimeoutError("Origin lookup capacity reached")
    try:
        with _borrow(
            "origin", **connection_settings("runtime"), connect_timeout=2,
            options=("-c search_path=pg_catalog,grigo -c default_transaction_read_only=on "
                     "-c lock_timeout=250 -c statement_timeout=750"),
        ) as conn:
            yield conn
    finally:
        _ORIGIN_SLOTS.release()
