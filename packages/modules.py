"""What every module that takes requests from visitors shares: forms now, booking next.

A module keeps its own tables, settings and rules. Here are the switch, the retry check,
the limit per visitor and the notices waiting to be sent.
"""

import hashlib
import ipaddress
import json
import logging
import re
import time
from contextlib import contextmanager
from os import getenv
from threading import Lock

from fastapi import HTTPException

from packages.local import db, get, put
from packages.oauth import real_login

log = logging.getLogger(__name__)
PER_SENDER, WINDOW = 5, 600
# shortcut: counted in this process, so no address is stored, and a restart starts over (the daily limit does not).
# Share it when a site runs on more than one server.
RECENT: dict[tuple[str, str, str], list[float]] = {}
RECENT_LOCK = Lock()


def hops():
    """How many proxies add to X-Forwarded-For. 0 when unset or not a number from 1 to 9."""
    value = getenv("GRIGO_FORWARDED_HOPS", "")
    return int(value) if re.fullmatch("[1-9]", value) else 0


def enabled(module):
    """Whether this server may take requests. Real ones need the operator's two settings."""
    if not (real_login(True) or real_login()):
        return True
    return getenv(f"GRIGO_{module.upper()}") == "1" and hops() > 0


def accepting(conn, module, site):
    return enabled(module) and get(conn, site, module, "open") is True


def set_open(conn, module, site, on):
    put(conn, site, module, "open", on)


@contextmanager
def store(scope="control", site=None):
    """The database with the notices table. A module adds its own tables to it."""
    # One notice to the founder per record. No answers here: only what to send and how it went.
    # infra/postgres/prototype/runtime.sql has the same table with its permissions.
    with db(scope, site=site) as conn:
        if getenv("GRIGO_STORAGE") == "rds":
            yield conn
            return
        conn.execute(
            """CREATE TABLE IF NOT EXISTS module_notices (
                site TEXT, module TEXT, record_id TEXT, created TEXT, state TEXT, attempt INTEGER,
                PRIMARY KEY(site, module, record_id)
            )"""
        )
        yield conn


def sender_of(request):
    """The visitor's address. Behind proxies only the hop they added can be trusted."""
    added = hops()
    chain = ",".join(request.headers.getlist("x-forwarded-for")).split(",")
    if added and len(chain) >= added:
        host = chain[-added].strip()
    else:
        host = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if address.version == 4 or address.ipv4_mapped:
        return str(getattr(address, "ipv4_mapped", None) or address)
    # One visitor can use every address of a /64.
    return str(ipaddress.ip_network((int(address), 64), strict=False))


def limit(module, site, sender, most=PER_SENDER):
    now = time.monotonic()
    with RECENT_LOCK:
        for old in [k for k, times in RECENT.items() if times[-1] <= now - WINDOW]:
            del RECENT[old]
        times = [t for t in RECENT.get((module, site, sender), []) if t > now - WINDOW]
        if len(times) >= most:
            raise HTTPException(429, "Too many submissions")
        RECENT[module, site, sender] = [*times, now]


def digest_of(body):
    return hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()


def earlier(conn, table, site, key, digest):
    """(id, created) stored by the first request with this key, or None. Other contents get 409.

    The table needs the columns site, request_key, digest, id and created.
    """
    old = conn.execute(
        f"SELECT id, created, digest FROM {table} WHERE site=? AND request_key=?", (site, key)
    ).fetchone()
    if old and old[2] != digest:
        raise HTTPException(409, "key reused")
    return old and (old[0], old[1])


def notify(conn, module, site, record, created):
    """Call it in the transaction that stores the record, so neither is stored without the other."""
    conn.execute("INSERT INTO module_notices VALUES (?,?,?,?,?,?)", (site, module, record, created, "waiting", 0))


def deliver(send):
    """Send each waiting notice and return how many were sent.

    send(module, site, record_id) returns True when sent and False when surely not, to try again
    next time. If it raises or this process dies, nobody knows, so the notice stays "sending"
    until settle(): it may have reached the founder, and sending again could repeat it.
    Give the provider the module and record id as its idempotency key.

    Nothing calls this yet: #192 picks the channel. Decide there what happens to the
    notices stored before the channel opened.
    """
    with store() as conn:
        waiting = conn.execute(
            "SELECT module, site, record_id, attempt + 1 FROM module_notices WHERE state='waiting' ORDER BY created"
        ).fetchall()
    sent = 0
    for module, site, record, attempt in waiting:
        with store() as conn:
            # Another worker may have taken it since the list was read.
            taken = conn.execute(
                "UPDATE module_notices SET state='sending', attempt=? "
                "WHERE module=? AND site=? AND record_id=? AND state='waiting' AND attempt=?",
                (attempt, module, site, record, attempt - 1),
            ).rowcount
        if not taken:
            continue
        try:
            done = send(module, site, record)
            if not isinstance(done, bool):  # a forgotten return must not send it twice
                raise TypeError("send must return True or False")
        except Exception as error:  # noqa: BLE001 - one unknown result must not stop the others
            log.warning("notice result unknown: %s", type(error).__name__)
            continue
        settle(module, site, record, attempt, done)
        sent += done
    return sent


def settle(module, site, record, attempt, sent):
    """Record the known result of one attempt: sent, or surely not sent and waiting again.

    A late or repeated answer about an earlier attempt must not release the one going on now.
    """
    with store() as conn:
        conn.execute(
            "UPDATE module_notices SET state=? "
            "WHERE module=? AND site=? AND record_id=? AND state='sending' AND attempt=?",
            ("sent" if sent else "waiting", module, site, record, attempt),
        )
