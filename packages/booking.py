"""The booking module: members of a site take one of a limited number of seats in a session.

A session is a class, event or tour at a set time. Names and phone numbers stay here:
never send them to logs, visits or AI.
"""

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from os import getenv
from uuid import uuid4

from fastapi import HTTPException
from pydantic import AwareDatetime, Field, model_validator

from packages import customers, forms, modules
from packages.forms import stamp
from packages.sitespec import Strict, plain
from packages.visits import live_page

MODULE = "booking"  # also its settings key and, in capitals, its GRIGO_ setting
PAGE_SIZE = 50
UPCOMING = 200  # sessions of one site that have not started
# Login gives no name or phone number, so the visitor writes them. Same checks as the forms module.
CONTACT = {"fields": [
    {"id": "name", "type": "text", "label": "이름", "required": True},
    {"id": "phone", "type": "phone", "label": "연락처", "required": True},
]}
# What the visitor agreed to. It cannot change while someone holds a seat.
TERMS = ("title", "startsAt", "endsAt", "cancelUntil")
COLUMNS = "id, title, starts, ends, closes, cancel_until, capacity, open"


class SessionInput(Strict):
    title: plain(60)
    startsAt: AwareDatetime
    endsAt: AwareDatetime
    # Without them visitors book and cancel until it starts.
    closesAt: AwareDatetime | None = None
    cancelUntil: AwareDatetime | None = None
    capacity: int = Field(ge=1, le=1000)
    # False takes no new bookings. The ones already made stay.
    open: bool = True

    @model_validator(mode="after")
    def validate_times(self):
        if self.endsAt <= self.startsAt:
            raise ValueError("endsAt must be after startsAt")
        for limit in (self.closesAt, self.cancelUntil):
            if limit and limit > self.startsAt:
                raise ValueError("closesAt and cancelUntil cannot be after startsAt")
        return self


class Reservation(Strict):
    sessionId: str
    # As the visitor saw it, so a changed time is never booked unnoticed.
    sessionVersion: str
    answers: dict[str, str]
    consent: bool


def enabled():
    return modules.enabled(MODULE)


def accepting(conn, site):
    return modules.accepting(conn, MODULE, site) and customers.accepting(conn, site)


def set_open(conn, site, on):
    if on and not customers.accepting(conn, site):
        raise HTTPException(409, "LOGIN_CLOSED")
    modules.set_open(conn, MODULE, site, on)


@contextmanager
def booking_store(scope="control", site=None):
    with modules.store(scope, site) as conn:
        create_tables(conn)
        yield conn


def create_tables(conn):
    if getenv("GRIGO_STORAGE") == "rds":
        return
    # infra/postgres/prototype/runtime.sql has the same tables with their permissions.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS booking_sessions (
            site TEXT, id TEXT, title TEXT, starts TEXT, ends TEXT, closes TEXT,
            cancel_until TEXT, capacity INTEGER, open INTEGER,
            PRIMARY KEY(site, id)
        )"""
    )
    # session keeps the terms of that moment.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS bookings (
            site TEXT, id TEXT, request_key TEXT, digest TEXT, created TEXT, session_id TEXT,
            member_id TEXT, session TEXT, answers TEXT, status TEXT, cancelled TEXT,
            PRIMARY KEY(site, id), UNIQUE(site, request_key)
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS bookings_session ON bookings (site, session_id, status)")
    # The bookings a founder cancelled. A new column would break the INSERT of the release before this one.
    conn.execute("CREATE TABLE IF NOT EXISTS booking_founder_cancels (site TEXT, id TEXT, PRIMARY KEY(site, id))")


def now():
    return stamp(datetime.now(UTC))


def taken(conn, site, session):
    return conn.execute(
        "SELECT COUNT(*) FROM bookings WHERE site=? AND session_id=? AND status='confirmed'", (site, session)
    ).fetchone()[0]


def version_of(session):
    terms = {key: session[key] for key in TERMS}
    return hashlib.sha256(json.dumps(terms, sort_keys=True).encode()).hexdigest()[:16]


def read(conn, site, row, booked=None):
    names = ("sessionId", "title", "startsAt", "endsAt", "closesAt", "cancelUntil", "capacity", "open")
    session = dict(zip(names, row, strict=True))
    if booked is None:
        booked = taken(conn, site, session["sessionId"])
    return {**session, "open": bool(session["open"]), "sessionVersion": version_of(session), "booked": booked}


def find(conn, site, session):
    row = conn.execute(f"SELECT {COLUMNS} FROM booking_sessions WHERE site=? AND id=?", (site, session)).fetchone()
    if not row:
        raise HTTPException(404, "unknown session")
    return read(conn, site, row)


def sessions(conn, site):
    """The sessions that have not started, the nearest first."""
    rows = conn.execute(
        f"SELECT {COLUMNS} FROM booking_sessions WHERE site=? AND starts>? ORDER BY starts, id", (site, now())
    ).fetchall()
    counts = dict(conn.execute(
        "SELECT session_id, COUNT(*) FROM bookings WHERE site=? AND status='confirmed' GROUP BY session_id",
        (site,),
    ).fetchall())
    return [read(conn, site, row, counts.get(row[0], 0)) for row in rows]


def save(conn, site, body, session=None):
    """Create a session, or change the one named."""
    start = stamp(body.startsAt)
    values = (body.title, start, stamp(body.endsAt), stamp(body.closesAt or body.startsAt),
              stamp(body.cancelUntil or body.startsAt), body.capacity, int(body.open))
    old = find(conn, site, session) if session else None
    if start <= now() and (not old or old["startsAt"] != start):
        raise HTTPException(422, "startsAt has passed")
    if not old:
        if len(sessions(conn, site)) >= UPCOMING:
            raise HTTPException(409, "SESSION_LIMIT")
        session = uuid4().hex
        conn.execute("INSERT INTO booking_sessions VALUES (?,?,?,?,?,?,?,?,?)", (site, session, *values))
        return find(conn, site, session)
    conn.execute(
        "UPDATE booking_sessions SET title=?, starts=?, ends=?, closes=?, cancel_until=?, capacity=?, open=? "
        "WHERE site=? AND id=?",
        (*values, site, session),
    )
    new = find(conn, site, session)
    # Raising undoes the update above.
    if new["booked"] > new["capacity"]:
        raise HTTPException(409, "CAPACITY_BELOW_BOOKED")
    if new["booked"] and new["sessionVersion"] != old["sessionVersion"]:
        raise HTTPException(409, "SESSION_BOOKED")
    return new


def offered(conn, site):
    """What visitors can choose from now."""
    if not live_page(conn, site):
        raise HTTPException(404, "no public page")
    if not accepting(conn, site):
        return {"open": False, "sessions": []}
    # SQLite creates module tables on the first write, not on a visitor's read.
    if isinstance(conn, sqlite3.Connection) and not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='booking_sessions'"
    ).fetchone():
        return {"open": True, "sessions": []}
    at = now()
    shown = ("sessionId", "sessionVersion", "title", "startsAt", "endsAt", "closesAt", "cancelUntil")
    return {"open": True, "sessions": [
        {**{key: s[key] for key in shown}, "left": s["capacity"] - s["booked"]}
        for s in sessions(conn, site) if s["open"] and s["closesAt"] > at
    ]}


def reserve(conn, site, member, key, body):
    """Confirm one seat. The store's write lock makes counting the seats and taking one a single step."""
    digest = modules.digest_of(body)
    key = f"{member}:{key}"  # another member's key must not reveal or reuse this booking
    # A retry gets its first booking, even after booking closed or the seat was given back.
    if old := modules.earlier(conn, "bookings", site, key, digest):
        return mine(conn, site, member, old[0])
    if not live_page(conn, site):
        raise HTTPException(404, "no public page")
    if not accepting(conn, site):
        raise HTTPException(403, "booking is closed")
    session, at = find(conn, site, body.sessionId), now()
    if not session["open"] or session["closesAt"] <= at:
        raise HTTPException(409, "SESSION_CLOSED")
    if body.sessionVersion != session["sessionVersion"]:
        raise HTTPException(409, "SESSION_CHANGED")
    # shortcut: one seat per member and session. Add a number of seats when groups should book together.
    if conn.execute(
        "SELECT 1 FROM bookings WHERE site=? AND session_id=? AND member_id=? AND status='confirmed'",
        (site, body.sessionId, member),
    ).fetchone():
        raise HTTPException(409, "ALREADY_BOOKED")
    if session["booked"] >= session["capacity"]:
        raise HTTPException(409, "SESSION_FULL")
    answers = forms.checked(CONTACT, body)
    modules.limit(MODULE, site, member)
    booking = uuid4().hex
    conn.execute(
        "INSERT INTO bookings VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (site, booking, key, digest, at, body.sessionId, member,
         json.dumps({k: session[k] for k in TERMS}, ensure_ascii=False),
         json.dumps(answers, ensure_ascii=False), "confirmed", None),
    )
    modules.notify(conn, MODULE, site, booking, at)
    return mine(conn, site, member, booking)


def listing(conn, site, before=None, member=None, only=None):
    """The newest bookings of a site or of one member, or the ones older than the booking named before."""
    where, values = "site=?", [site]
    for column, value in (("member_id", member), ("id", only)):
        if value is not None:
            where += f" AND {column}=?"
            values.append(value)
    if before:
        last = conn.execute(f"SELECT created, id FROM bookings WHERE {where} AND id=?", (*values, before)).fetchone()
        if not last:
            raise HTTPException(404, "unknown booking")
        where += " AND (created, id) < (?, ?)"
        values += last
    rows = conn.execute(
        "SELECT id, created, session_id, status, cancelled, session, answers, EXISTS(SELECT 1 FROM "
        "booking_founder_cancels f WHERE f.site=bookings.site AND f.id=bookings.id) "
        f"FROM bookings WHERE {where} "
        "ORDER BY created DESC, id DESC LIMIT ?",
        (*values, PAGE_SIZE + 1),
    ).fetchall()
    items = [
        {"bookingId": booking, "bookedAt": created, "sessionId": session, "status": status, "cancelledAt": cancelled,
         "cancelledBy": ("founder" if founder else "member") if cancelled else None,
         **json.loads(terms), **json.loads(answers)}
        for booking, created, session, status, cancelled, terms, answers, founder in rows[:PAGE_SIZE]
    ]
    return {"items": items, "next": items[-1]["bookingId"] if len(rows) > PAGE_SIZE else None}


def mine(conn, site, member, booking):
    """One booking of this member, or of anyone when member is None: only for the founder."""
    found = listing(conn, site, member=member, only=booking)["items"]
    if not found:
        raise HTTPException(404, "unknown booking")
    return found[0]


def cancel(conn, site, member, booking):
    """Give the seat back. Works after booking or the page closed, and repeating it changes nothing.

    The founder (member None) may cancel any booking until it starts, a member their own until cancelUntil.
    When both cancel, the first one stays and the other gets its result.
    """
    found = mine(conn, site, member, booking)
    if found["status"] == "cancelled":
        return found
    at = now()
    if member is not None and found["cancelUntil"] <= at:
        raise HTTPException(409, "CANCEL_CLOSED")
    if found["startsAt"] <= at:
        raise HTTPException(409, "SESSION_STARTED")
    conn.execute(
        "UPDATE bookings SET status='cancelled', cancelled=? WHERE site=? AND id=? AND status='confirmed'",
        (at, site, booking),
    )
    if member is None:
        conn.execute("INSERT INTO booking_founder_cancels VALUES (?,?)", (site, booking))
    return mine(conn, site, member, booking)


def ahead(conn, site):
    """Whether someone holds a seat in a session that has not started. Takes any open store."""
    create_tables(conn)
    return bool(conn.execute(
        "SELECT 1 FROM booking_sessions s JOIN bookings b ON b.site=s.site AND b.session_id=s.id "
        "WHERE s.site=? AND s.starts>? AND b.status='confirmed' LIMIT 1", (site, now())
    ).fetchone())


def needs_login(conn, site):
    """Whether visitors still have to sign in to book, or to see or cancel a booking ahead."""
    return modules.accepting(conn, MODULE, site) or ahead(conn, site)
