"""BOOK: isolated PostgreSQL only. HTTP handlers run with feature-specific logins."""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi import HTTPException
from psycopg import sql
from psycopg.conninfo import make_conninfo
from test_booking import GOOD, at, manage, plan, public
from test_postgres_boundaries import PROTOTYPE, isolated_databases, split_urls  # noqa: F401

from infra.smoke.check_postgres_connection import validate_dsn
from packages import booking, modules
from packages.login import digest, login_store
from packages.split_runtime import session
from workers.release.worker import run_once

SITE, OTHER = "founder-b", "founder-a"
URL = "/sites/" + SITE


@pytest.fixture(scope="module")
def booking_roles():
    base = os.getenv("GRIGO_POSTGRES_INTEGRATION_URL")
    if not base:
        pytest.skip("Requires an isolated disposable PostgreSQL test cluster")
    validate_dsn(base, local=True)
    roles = ("grigo_booking_owner", "grigo_booking_public", "grigo_customers_owner")
    created, logins = [], {}
    with psycopg.connect(base, autocommit=True) as admin:
        if admin.execute("SELECT 1 FROM pg_roles WHERE rolname = ANY(%s)", (list(roles),)).fetchone():
            pytest.skip("Use a disposable cluster without existing test roles")
        try:
            for role in roles:
                admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS").format(sql.Identifier(role)))
                created.append(role)
            for scope in ("owner", "public"):
                for target in ("sandbox", "live"):
                    login, password = "booking_t_" + uuid4().hex, uuid4().hex
                    admin.execute(sql.SQL(
                        "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS PASSWORD {} IN ROLE {}"
                    ).format(sql.Identifier(login), sql.Literal(password), sql.Identifier("grigo_booking_" + scope)))
                    created.append(login)
                    logins[scope, target] = (login, password)
            yield logins
        finally:
            for role in reversed(created):
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


@pytest.fixture
def connected(booking_roles, isolated_databases, split_urls, monkeypatch):  # noqa: F811
    base, dbs, _, _ = isolated_databases
    monkeypatch.setattr(modules, "RECENT", {})
    with psycopg.connect(base, autocommit=True) as admin:
        for (scope, target), (login, password) in booking_roles.items():
            admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(dbs[target]), sql.Identifier(login)
            ))
            monkeypatch.setenv(
                f"GRIGO_TEST_BOOKING_{scope.upper()}_{target.upper()}_URL",
                make_conninfo(base, dbname=dbs[target], user=login, password=password),
            )
    for target in ("sandbox", "live"):
        with psycopg.connect(split_urls[target]) as db:
            for file in ("customers.sql", "booking-grants.sql"):
                db.execute((PROTOTYPE / file).read_text(encoding="utf8"))
    return split_urls


def member(name):
    # Same hashed, site-scoped mock session as the existing visitor login.
    cookie = uuid4().hex
    with login_store("runtime") as db:
        db.execute("INSERT INTO logins VALUES (?,'session',?,'google',?,?)",
                   (SITE, digest("mock:" + cookie), name, int(time.time()) + 600))
    return {"Cookie": f"grigo_student_{SITE}={cookie}"}


def submit(slot, headers, key="reserve", **changes):
    payload = {"sessionId": slot["sessionId"], "sessionVersion": slot["sessionVersion"],
               "answers": GOOD, "consent": True} | changes
    return public.post(URL + "/bookings", headers={**headers, "Idempotency-Key": key}, json=payload)


def owner(path, body=None, **kwargs):
    return manage(path, body, site="b", **kwargs)


def login_required(url, site=SITE):
    with psycopg.connect(url) as raw:
        raw.execute("SET LOCAL ROLE grigo_customers_owner")
        raw.execute("SELECT set_config('grigo.tenant_id', %s, true)", (site,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), raw.transaction():
            raw.execute("SELECT answers FROM grigo_booking.bookings")
        return raw.execute("SELECT required FROM grigo_booking.login_required").fetchone()[0]


def test_split_booking_last_seat_once_and_cancellation_after_closing(connected):
    assert owner("booking", {"open": True}).json() == {"open": True}
    assert login_required(connected["live"]) and not login_required(connected["live"], OTHER)
    body = plan(capacity=1)
    first = owner("booking/sessions", body)
    assert first.status_code == 201
    slot = first.json()
    assert owner("booking/sessions", body).json() == slot
    assert owner("booking/sessions", {**body, "capacity": 4}).status_code == 409
    assert public.get(URL + "/booking").json()["sessions"][0]["left"] == 1
    assert submit(slot, {}).status_code == 401
    members = [member(f"test-{i}") for i in range(6)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda h: submit(slot, h), members))
    assert [r.status_code for r in results].count(201) == 1
    assert [r.json().get("detail") for r in results].count("SESSION_FULL") == 5
    winner = next(i for i, result in enumerate(results) if result.status_code == 201)
    headers, other = members[winner], members[(winner + 1) % len(members)]
    item = results[winner].json()
    assert submit(slot, headers).json() == item
    assert submit(slot, headers, consent=False).status_code == 409
    assert submit(slot, headers, key="again").json()["detail"] == "ALREADY_BOOKED"
    assert public.get(URL + "/booking").json()["sessions"][0]["left"] == 0
    assert public.get(URL + "/bookings", headers=headers).json()["items"] == [item]
    assert public.get(URL + "/bookings", headers=other).json()["items"] == []
    assert owner("bookings").json()["items"] == [item]
    assert owner("bookings", owner="a").status_code == 403
    assert manage("bookings").json()["items"] == []
    path = URL + "/bookings/" + item["bookingId"] + "/cancel"
    assert public.post(path, headers=other).status_code == 404
    assert owner("booking", {"open": False}).status_code == 200
    assert login_required(connected["live"])
    assert submit(slot, other).status_code == 403
    with ThreadPoolExecutor(max_workers=3) as pool:
        cancellations = list(pool.map(lambda _: public.post(path, headers=headers).json(), range(3)))
    assert cancellations[0] == cancellations[1] == cancellations[2]
    assert cancellations[0]["status"] == "cancelled"
    assert submit(slot, headers).json() == cancellations[0]
    assert not login_required(connected["live"])
    assert owner("booking", {"open": True}).status_code == 200
    assert public.get(URL + "/booking").json()["sessions"][0]["left"] == 1
    with psycopg.connect(connected["live"]) as db:
        assert db.execute("SELECT count(*) FROM grigo_booking.bookings").fetchone() == (1,)
        assert db.execute("SELECT module,state,attempt FROM grigo_modules.module_notices").fetchall() == [
            ("booking", "waiting", 0)
        ]


def test_split_booking_active_release_and_atomic_notice(connected, monkeypatch):
    assert manage("booking", {"open": True}).json()["detail"] == "LOGIN_CLOSED"
    with psycopg.connect(connected["live"]) as db:
        db.execute("INSERT INTO grigo_customers.settings VALUES (%s,true)", (OTHER,))
    assert manage("booking", {"open": True}).status_code == 200
    assert public.get("/sites/" + OTHER + "/booking").status_code == 404
    assert owner("booking", {"open": True}).status_code == 200
    slot = owner("booking/sessions", plan(title="상담", capacity=2)).json()
    headers = member("test")
    assert submit(slot, headers, sessionVersion="old").json()["detail"] == "SESSION_CHANGED"
    assert submit(slot, headers, consent=False).status_code == 422

    def failure(*args):
        raise HTTPException(503, "notice failure")

    with monkeypatch.context() as patch:
        patch.setattr(modules, "notify", failure)
        assert submit(slot, headers).status_code == 503
    assert owner("bookings").json()["items"] == []
    assert public.get(URL + "/booking").json()["sessions"][0]["left"] == 2
    accepted = submit(slot, headers)
    assert accepted.status_code == 201
    with psycopg.connect(connected["live"]) as db:
        db.execute("UPDATE grigo_delivery.active SET generation=0, release_id=NULL, spec=NULL, digest=NULL "
                   "WHERE site_id=%s", (SITE,))
    assert public.get(URL + "/booking").status_code == 404
    assert submit(slot, member("next")).status_code == 404
    assert submit(slot, headers).json() == accepted.json()
    path = URL + "/bookings/" + accepted.json()["bookingId"] + "/cancel"
    assert public.post(path, headers=headers).json()["status"] == "cancelled"


def test_split_booking_terms_capacity_and_cursor(connected, monkeypatch):
    assert owner("booking", {"open": True}).status_code == 200
    terms = plan(capacity=2, cancelUntil=at(-1))
    slot = owner("booking/sessions", terms).json()
    first, second = member("first"), member("second")
    a, b = submit(slot, first).json(), submit(slot, second).json()
    assert a["bookingId"] != b["bookingId"]
    path = "booking/sessions/" + slot["sessionId"]
    assert owner(path, terms | {"capacity": 1}).json()["detail"] == "CAPACITY_BELOW_BOOKED"
    assert owner(path, terms | {"title": "다른 일정"}).json()["detail"] == "SESSION_BOOKED"
    cancel = URL + "/bookings/" + a["bookingId"] + "/cancel"
    assert public.post(cancel, headers=first).json()["detail"] == "CANCEL_CLOSED"
    assert owner("booking/sessions").json() == [slot | {"booked": 2}]
    assert public.get(URL + "/bookings?before=" + b["bookingId"], headers=first).status_code == 404
    monkeypatch.setattr(booking, "PAGE_SIZE", 1)
    page = owner("bookings").json()
    assert page == {"items": [b], "next": b["bookingId"]}
    assert owner("bookings?before=" + page["next"]).json() == {"items": [a], "next": None}


def denied(raw, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege), raw.transaction():
        raw.execute(statement)


def test_split_booking_roles_tenant_and_member_boundaries(connected):
    assert owner("booking", {"open": True}).status_code == 200
    slot = owner("booking/sessions", plan()).json()
    first = submit(slot, member("first")).json()
    assert submit(slot, member("second")).status_code == 201
    with session(SITE, "booking", owner=False) as raw:
        assert raw.execute("SELECT current_user").fetchone() == ("grigo_booking_public",)
        assert raw.execute("SELECT count(*) FROM grigo_booking.bookings").fetchone() == (0,)
        assert raw.execute("SELECT booked FROM grigo_booking.seats").fetchall() == [(2,)]
        raw.execute("SELECT set_config('grigo.booking_member', 'first', true)")
        assert raw.execute("SELECT id FROM grigo_booking.bookings").fetchall() == [(first["bookingId"],)]
        assert raw.execute(
            "UPDATE grigo_booking.bookings SET status='cancelled', cancelled='now' WHERE member_id='second'"
        ).rowcount == 0
        denied(raw, "UPDATE grigo_booking.bookings SET status='confirmed'")
        denied(raw, "UPDATE grigo_booking.bookings SET answers='{}'")
        denied(raw, "UPDATE grigo_booking.booking_sessions SET capacity=1")
        denied(raw, "SELECT * FROM grigo_booking.session_keys")
        denied(raw, "SELECT * FROM grigo_modules.module_notices")
        denied(raw, "INSERT INTO grigo_modules.module_notices VALUES ('founder-b','forms','id','now','waiting',0)")
    with session(SITE, "booking", owner=True) as raw:
        assert raw.execute("SELECT current_user").fetchone() == ("grigo_booking_owner",)
        assert len(raw.execute("SELECT answers FROM grigo_booking.bookings").fetchall()) == 2
        denied(raw, "SELECT member_id FROM grigo_booking.bookings")
        denied(raw, "UPDATE grigo_booking.bookings SET status='cancelled'")
        denied(raw, "DELETE FROM grigo_booking.booking_sessions")
        denied(raw, "UPDATE grigo_customers.settings SET is_open=false")
    with session(OTHER, "booking", owner=True) as raw:
        assert raw.execute("SELECT booked FROM grigo_booking.seats").fetchall() == []
        assert raw.execute("SELECT answers FROM grigo_booking.bookings").fetchall() == []
        assert raw.execute("SELECT id FROM grigo_booking.booking_sessions").fetchall() == []
        denied(raw, "INSERT INTO grigo_booking.settings VALUES ('not-this-tenant', true)")


def test_split_booking_target_and_misconfiguration(connected, monkeypatch):
    key = "GRIGO_TEST_BOOKING_OWNER_LIVE_URL"
    with monkeypatch.context() as patch:
        patch.delenv(key)
        patch.delenv("GRIGO_TEST_BOOKING_PUBLIC_LIVE_URL")
        assert owner("booking").status_code == 501
        assert public.get(URL + "/booking").status_code == 501
        for wrong in (connected["live"], os.environ["GRIGO_TEST_BOOKING_OWNER_SANDBOX_URL"]):
            patch.setenv(key, wrong)
            assert owner("booking").status_code == 503
    assert owner("booking", {"open": True}).status_code == 200
    slot = owner("booking/sessions", plan()).json()
    with monkeypatch.context() as patch:
        patch.setenv("GRIGO_RUNTIME_TARGET", "sandbox")
        patch.setenv("GRIGO_DELIVERY_TARGET", "sandbox")
        assert public.get(URL + "/booking").json() == {"open": False, "sessions": []}
        assert owner("booking/sessions").json() == []
        assert owner("booking/sessions", plan(title="별도 일정")).status_code == 201
    assert owner("booking/sessions").json() == [slot]
    assert public.get(URL + "/booking").json()["open"]


def test_split_booking_republish_and_restore_keep_reservations(connected):
    def deliver(key, body):
        pending = owner("releases", body, key=key)
        assert pending.status_code == 202
        with psycopg.connect(connected["control"], autocommit=True) as worker:
            assert run_once(worker, lambda target: psycopg.connect(connected[target])) == (1, 0)
        status = owner("releases/" + pending.json()["requestId"])
        assert status.json()["status"] == "live"

    assert owner("booking", {"open": True}).status_code == 200
    slot = owner("booking/sessions", plan()).json()
    headers = member("first")
    item = submit(slot, headers).json()
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "requests.json"
    deliver("publish", json.loads(fixture.read_text(encoding="utf8"))["publishB"])
    assert public.get(URL + "/booking").json()["sessions"][0]["left"] == 1
    assert submit(slot, member("second")).status_code == 201
    original = owner("releases").json()[-1]
    deliver("restore", {"expectedGeneration": 2, "targetGeneration": 1, "targetHash": original["specHash"]})
    assert [r["generation"] for r in owner("releases").json()] == [3, 2, 1]
    assert submit(slot, headers).json() == item
    assert len(owner("bookings").json()["items"]) == 2
    assert submit(slot, member("third")).json()["detail"] == "SESSION_FULL"
    assert public.post(URL + "/bookings/" + item["bookingId"] + "/cancel", headers=headers).status_code == 200
    assert public.get(URL + "/booking").json()["sessions"][0]["left"] == 1
