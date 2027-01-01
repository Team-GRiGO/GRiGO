"""Opt-in local split storage for the existing, single-seat booking rules."""

import hashlib
import json
from contextlib import contextmanager

from fastapi import HTTPException

from packages import customers, split_runtime


class Connection:
    """Reuse the booking SQL without initializing any tables under the API role."""

    def __init__(self, raw):
        self.raw = raw

    def execute(self, query, params=()):
        return self.raw.execute(query.replace("?", "%s"), params)

    def live(self, site):
        return split_runtime.active_page(self.raw, site)

    def login_open(self, site):
        if site == customers.DEMO:
            return True
        row = self.execute("SELECT is_open FROM grigo_customers.settings WHERE site=?", (site,)).fetchone()
        return customers.enabled() and bool(row and row[0])

    def accepting(self, site):
        row = self.execute("SELECT is_open FROM grigo_booking.settings WHERE site=?", (site,)).fetchone()
        return bool(row and row[0]) and self.login_open(site)

    def set_open(self, site, on):
        if on and not self.login_open(site):
            raise HTTPException(409, "LOGIN_CLOSED")
        self.execute(
            "INSERT INTO grigo_booking.settings(site,is_open) VALUES (?,?) "
            "ON CONFLICT (site) DO UPDATE SET is_open=excluded.is_open", (site, on),
        )

    def taken(self, site, session):
        row = self.execute(
            "SELECT booked FROM grigo_booking.seats WHERE site=? AND session_id=?", (site, session),
        ).fetchone()
        return row[0] if row else 0

    def create_once(self, site, key, fields, create):
        # The owner's idempotency record belongs to the selected target, not
        # the control database. The session and its key commit together.
        digest = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
        old = self.execute(
            "SELECT digest, result FROM grigo_booking.session_keys WHERE site=? AND request_key=?", (site, key),
        ).fetchone()
        if old:
            if old[0] != digest:
                raise HTTPException(409, "key reused")
            return old[1]
        result = create()
        self.execute(
            "INSERT INTO grigo_booking.session_keys VALUES (?,?,?,?::jsonb)",
            (site, key, digest, json.dumps(result)),
        )
        return result


@contextmanager
def store(site, scope, member):
    if not site or scope not in {"control", "runtime"} or (scope == "control" and member is not None):
        raise HTTPException(503, "Invalid booking scope")
    with split_runtime.session(site, "booking", owner=scope == "control") as raw:
        raw.execute("SET LOCAL search_path = pg_catalog, grigo_booking, grigo_modules, pg_temp")
        raw.execute("SELECT set_config('grigo.booking_member', %s, true)", (member or "",))
        yield Connection(raw)
