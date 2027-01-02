import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from main import app
from runtime import app as public_app

from packages import booking, modules
from packages.local import db, put
from packages.login import digest, login_store
from packages.sitespec import A

control, public = TestClient(app), TestClient(public_app)
SITE = "founder-a"
GOOD = {"name": "홍길동", "phone": "010-0000-0000"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    for name in ("GRIGO_SPLIT_DB_TEST", "GRIGO_BOOKING", "GRIGO_CUSTOMERS", "GRIGO_FORWARDED_HOPS"):
        monkeypatch.delenv(name, raising=False)
    modules.RECENT.clear()
    with db() as c:
        for site in (SITE, "founder-b"):
            put(c, site, "active", "current", {"siteId": site, "releaseId": "r1", "spec": A["spec"]})
            put(c, site, "customers", "open", True)
            put(c, site, "booking", "open", True)


def at(hours):
    return (datetime.now(UTC) + timedelta(hours=hours)).isoformat()


def manage(path, body=None, site="a", owner=None, key="k"):
    headers = {"Authorization": f"Bearer dev-{owner or site}", "Idempotency-Key": key}
    url = f"/v1/sites/founder-{site}/{path}"
    return control.get(url, headers=headers) if body is None else control.post(url, headers=headers, json=body)


def plan(**change):
    return {"title": "도자기 수업", "startsAt": at(48), "endsAt": at(50), "capacity": 2} | change


def add(site="a", key="k", **change):
    reply = manage("booking/sessions", plan(**change), site=site, key=key)
    assert reply.status_code == 201, reply.text
    return reply.json()


def signed(member, site=SITE):
    """The cookie of a member, as login would leave it."""
    with login_store("runtime") as c:
        c.execute("INSERT OR REPLACE INTO logins VALUES (?,'session',?,'google',?,?)",
                  (site, digest("mock:" + member), member, int(time.time()) + 600))
    return {"Cookie": f"grigo_student_{site}={member}"}


def book(session, member="m1", key="k1", site=SITE, answers=GOOD, consent=True, **change):
    body = {"sessionId": session["sessionId"], "sessionVersion": session["sessionVersion"],
            "answers": answers, "consent": consent} | change
    headers = {"Idempotency-Key": key} | (signed(member, site) if member else {})
    return public.post(f"/sites/{site}/bookings", json=body, headers=headers)


def cancel(booked, member="m1", site=SITE):
    return public.post(f"/sites/{site}/bookings/{booked['bookingId']}/cancel", headers=signed(member, site))


def own(member="m1", site=SITE):
    return public.get(f"/sites/{site}/bookings", headers=signed(member, site)).json()["items"]


def left(session):
    found = public.get(f"/sites/{SITE}/booking").json()["sessions"]
    return next((s["left"] for s in found if s["sessionId"] == session["sessionId"]), None)


def notices():
    with modules.store() as c:
        return c.execute("SELECT COUNT(*) FROM module_notices WHERE module='booking'").fetchone()[0]


def test_public_offer_before_first_session_does_not_create_booking_tables():
    response = public.get(f"/sites/{SITE}/booking")
    assert response.status_code == 200
    assert response.json() == {"open": True, "sessions": []}
    with db(read_only=True) as c:
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='booking_sessions'").fetchone()


def test_public_offer_reads_while_another_writer_holds_the_lock():
    session = add()
    with db() as writer:
        put(writer, SITE, "uncommitted", "current", {})
        response = public.get(f"/sites/{SITE}/booking")
        assert response.status_code == 200
        assert response.json()["sessions"][0]["sessionId"] == session["sessionId"]


def test_session_list_counts_confirmed_bookings_in_one_query():
    first, second = add(), add(key="second")
    assert book(first).status_code == 201
    queries = []
    with db(read_only=True) as c:
        c.set_trace_callback(queries.append)
        listed = {s["sessionId"]: s["booked"] for s in booking.sessions(c, SITE)}
    assert listed == {first["sessionId"]: 1, second["sessionId"]: 0}
    counts = [q for q in queries if "COUNT(*)" in q]
    assert len(counts) == 1 and "GROUP BY session_id" in counts[0]


def test_last_seat_goes_to_one_of_fifty_and_returns_once():
    session = add(capacity=1)
    body = booking.Reservation(sessionId=session["sessionId"], sessionVersion=session["sessionVersion"],
                               answers=GOOD, consent=True)

    def take(n):
        try:
            with booking.booking_store("runtime") as c:
                return booking.reserve(c, SITE, f"m{n}", "k", body)
        except HTTPException as error:
            return error.detail

    with ThreadPoolExecutor(50) as pool:
        results = list(pool.map(take, range(50)))
    winner = [(n, r) for n, r in enumerate(results) if isinstance(r, dict)]
    assert len(winner) == 1 and results.count("SESSION_FULL") == 49
    assert left(session) == 0 and notices() == 1
    (n, booked), = winner
    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(lambda _: cancel(booked, f"m{n}"), range(8)))
    assert {r.status_code for r in replies} == {200}
    assert len({json.dumps(r.json()) for r in replies}) == 1
    assert left(session) == 1


def test_booking_needs_a_login_of_the_same_site():
    session = add()
    assert book(session, member=None).status_code == 401
    other = signed("m1", "founder-b")
    headers = {"Idempotency-Key": "k", "Cookie": other["Cookie"].replace("founder-b", SITE)}
    assert public.post(f"/sites/{SITE}/bookings", json={}, headers=headers).status_code == 401
    assert public.get(f"/sites/{SITE}/bookings", headers=other).status_code == 401
    # A session of one site cannot be booked through another.
    assert book(session, site="founder-b").status_code == 404


def test_retry_returns_the_first_booking_and_keys_belong_to_a_member():
    session = add()
    first = book(session)
    assert first.status_code == 201
    assert {**GOOD, "title": "도자기 수업", "status": "confirmed"}.items() <= first.json().items()
    assert book(session).json() == first.json()
    assert book(session, answers=GOOD | {"name": "다른 이름"}).status_code == 409
    assert book(session, key="k2").json()["detail"] == "ALREADY_BOOKED"
    other = book(session, member="m2")  # the same key and answers
    assert other.status_code == 201 and other.json()["bookingId"] != first.json()["bookingId"]
    assert notices() == 2
    cancel(first.json())
    manage("booking", {"open": False})
    assert book(session).json()["status"] == "cancelled"
    manage("booking", {"open": True})
    assert book(session, key="k3").status_code == 201


def test_members_see_and_cancel_only_their_own():
    booked = book(add()).json()
    assert own() == [booked] and own("m2") == []
    assert cancel(booked, "m2").status_code == 404
    assert cancel(booked, site="founder-b").status_code == 404
    assert own()[0]["status"] == "confirmed"
    assert public.get(f"/sites/{SITE}/bookings?before={booked['bookingId']}", headers=signed("m2")).status_code == 404


def test_closed_changed_and_started_sessions_are_refused(monkeypatch):
    session = add()
    path = "booking/sessions/" + session["sessionId"]
    assert manage(path, plan(title="물레 수업")).status_code == 200
    assert book(session).json()["detail"] == "SESSION_CHANGED"
    session = manage(path, plan(open=False)).json()
    assert left(session) is None
    assert book(session).json()["detail"] == "SESSION_CLOSED"
    session = manage(path, plan(closesAt=at(1), cancelUntil=at(2))).json()
    booked = book(session).json()
    real = booking.now
    monkeypatch.setattr(booking, "now", lambda: booking.stamp(datetime.now(UTC) + timedelta(hours=1.5)))
    assert left(session) is None
    assert book(session, member="m2").json()["detail"] == "SESSION_CLOSED"
    monkeypatch.setattr(booking, "now", lambda: booking.stamp(datetime.now(UTC) + timedelta(hours=3)))
    assert cancel(booked).json()["detail"] == "CANCEL_CLOSED"
    monkeypatch.setattr(booking, "now", real)
    assert cancel(booked).status_code == 200


def test_terms_and_capacity_hold_while_seats_are_taken():
    terms = plan()
    session = add(**terms)
    path = "booking/sessions/" + session["sessionId"]
    mine = [book(session, member=m).json() for m in ("m1", "m2")]
    assert manage(path, terms | {"capacity": 1}).json()["detail"] == "CAPACITY_BELOW_BOOKED"
    for change in ({"startsAt": at(49)}, {"title": "다른 수업"}, {"cancelUntil": at(1)}):
        assert manage(path, terms | change).json()["detail"] == "SESSION_BOOKED"
    assert manage("booking/sessions").json() == [session | {"booked": 2}]
    assert manage(path, terms | {"capacity": 3}).json()["capacity"] == 3
    for booked, member in zip(mine, ("m1", "m2"), strict=True):
        cancel(booked, member)
    assert manage(path, terms | {"title": "다른 수업"}).status_code == 200
    assert own()[0]["title"] == "도자기 수업"  # as it was booked


def test_wrong_answers_take_no_seat():
    session = add()
    wrong = book(session, answers={"name": " ", "phone": "1", "job": "x"}, consent=False)
    assert wrong.status_code == 422
    assert wrong.json()["detail"]["fields"].keys() == {"name", "phone", "job", "consent"}
    assert left(session) == 2 and notices() == 0


@pytest.mark.parametrize("change", [
    {"endsAt": at(47)}, {"startsAt": at(-1)}, {"closesAt": at(49)}, {"cancelUntil": at(49)},
    {"capacity": 0}, {"title": " "}, {"startsAt": "2099-01-01T10:00:00", "endsAt": "2099-01-01T11:00:00"},
])
def test_impossible_sessions_are_refused(change):
    assert manage("booking/sessions", plan(**change)).status_code == 422


def test_creating_a_session_again_makes_one():
    body = plan()
    first = manage("booking/sessions", body)
    assert manage("booking/sessions", body).json() == first.json()
    assert manage("booking/sessions", body | {"capacity": 9}).status_code == 409
    assert len(manage("booking/sessions").json()) == 1


def test_booking_and_login_switches_depend_on_each_other():
    session = add()
    booked = book(session).json()
    assert manage("customers", {"open": False}).json()["detail"] == "BOOKING_NEEDS_LOGIN"
    assert manage("booking", {"open": False}).status_code == 200
    assert public.get(f"/sites/{SITE}/booking").json() == {"open": False, "sessions": []}
    assert book(session, member="m2").status_code == 403
    # Someone still has to be able to cancel.
    assert manage("customers", {"open": False}).status_code == 409
    assert cancel(booked).status_code == 200
    assert manage("customers", {"open": False}).status_code == 200
    assert manage("booking", {"open": True}).json()["detail"] == "LOGIN_CLOSED"


def test_closed_page_takes_no_booking_but_lets_members_cancel():
    session = add()
    booked = book(session).json()
    with db() as c:
        put(c, SITE, "publication", "reopenUntil", at(24))
    assert public.get(f"/sites/{SITE}/booking").status_code == 404
    assert book(session, member="m2").status_code == 404
    assert cancel(booked).status_code == 200


def unpublish():
    with db() as c:
        put(c, SITE, "publication", "reopenUntil", at(24))


def start_login():
    return public.get("/auth/google/start", params={"site": SITE}, follow_redirects=False)


def test_closed_page_lets_members_sign_in_only_while_someone_booked_ahead():
    session = add()
    booked = book(session).json()
    unpublish()
    closed = public.get(f"/sites/{SITE}")
    assert (closed.status_code, closed.json()) == (503, {"errorCode": "SITE_UNPUBLISHED", "bookings": True})
    started = start_login()
    assert started.status_code == 307
    with TestClient(public_app, follow_redirects=False) as browser:
        back = browser.get(browser.get("/auth/google/start", params={"site": SITE}).headers["location"])
        assert back.status_code == 307 and browser.get(f"/sites/{SITE}/bookings").json()["items"] == []
    assert cancel(booked).status_code == 200
    assert public.get(f"/sites/{SITE}").json() == {"errorCode": "SITE_UNPUBLISHED"}
    assert start_login().status_code == 404
    # One that started, or login the founder closed, does not open it either.
    book(session, member="m2")
    with booking.booking_store() as c:
        c.execute("UPDATE bookings SET status='confirmed'")
        c.execute("UPDATE booking_sessions SET starts=?", (at(-1),))
    assert start_login().status_code == 404
    with booking.booking_store() as c:
        c.execute("UPDATE booking_sessions SET starts=?", (at(1),))
        put(c, SITE, "customers", "open", False)
    assert start_login().status_code == 403
    assert public.get(f"/sites/{SITE}").json() == {"errorCode": "SITE_UNPUBLISHED"}


def test_founder_cancels_until_it_starts_and_the_first_cancel_stays(monkeypatch):
    session = add(capacity=3, cancelUntil=at(1))
    late, early, started = (book(session, member=m).json() for m in ("m1", "m2", "m3"))
    assert late["cancelledBy"] is None
    path = "bookings/{}/cancel".format
    assert manage(path(late["bookingId"]), {}, owner="b").status_code == 403
    assert manage(path(late["bookingId"]), {}, site="b").status_code == 404
    mine = cancel(early, "m2").json()
    assert mine["cancelledBy"] == "member" and manage(path(early["bookingId"]), {}).json() == mine
    monkeypatch.setattr(booking, "now", lambda: booking.stamp(datetime.now(UTC) + timedelta(hours=2)))
    assert cancel(late).json()["detail"] == "CANCEL_CLOSED"
    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(lambda _: manage(path(late["bookingId"]), {}), range(8)))
    assert {r.status_code for r in replies} == {200} and len({r.text for r in replies}) == 1
    assert replies[0].json()["cancelledBy"] == "founder"
    assert cancel(late).json() == replies[0].json() == own()[0]
    assert left(session) == 2
    monkeypatch.setattr(booking, "now", lambda: booking.stamp(datetime.now(UTC) + timedelta(hours=49)))
    assert manage(path(started["bookingId"]), {}).json()["detail"] == "SESSION_STARTED"


def test_founder_and_member_cancelling_together_get_one_result():
    session = add(capacity=1)
    for n in range(3):
        booked = book(session, key=f"k{n}").json()
        with ThreadPoolExecutor(8) as pool:
            replies = list(pool.map(
                lambda i, b=booked: cancel(b) if i % 2 else manage(f"bookings/{b['bookingId']}/cancel", {}), range(8)))
        assert {r.status_code for r in replies} == {200} and len({r.text for r in replies}) == 1
        assert left(session) == 1


def test_only_the_owner_manages_and_reads_bookings(monkeypatch):
    monkeypatch.setattr(booking, "PAGE_SIZE", 2)
    session = add(capacity=5)
    made = [book(session, member=f"m{n}").json()["bookingId"] for n in range(5)]
    for path, body in (("bookings", None), ("booking", {"open": False}), ("booking/sessions", plan()),
                       ("booking/sessions/" + session["sessionId"], plan())):
        assert manage(path, body, owner="b").status_code == 403
    assert manage("booking/sessions/" + session["sessionId"], plan(), site="b").status_code == 404
    found, before = [], ""
    while before is not None:
        page = manage("bookings" + (f"?before={before}" if before else "")).json()
        found += [b["bookingId"] for b in page["items"]]
        before = page["next"]
    assert found == made[::-1]
    assert manage("bookings", site="b").json()["items"] == []


def test_one_member_cannot_keep_taking_seats():
    session = add()
    for n in range(modules.PER_SENDER):
        cancel(book(session, key=f"k{n}").json())
    assert book(session, key="more").status_code == 429
    assert book(session, member="m2").status_code == 201


def test_real_login_server_needs_the_settings(monkeypatch):
    monkeypatch.setenv("GRIGO_AUTH_MODE", "oauth")
    assert manage("booking", {"open": True}).status_code == 503
    monkeypatch.setenv("GRIGO_BOOKING", "1")
    monkeypatch.setenv("GRIGO_FORWARDED_HOPS", "1")
    assert manage("booking", {"open": True}).json()["detail"] == "LOGIN_CLOSED"
    monkeypatch.setenv("GRIGO_CUSTOMERS", "1")
    assert manage("booking", {"open": True}).status_code == 200


def test_split_databases_take_no_bookings(monkeypatch):
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "1")
    assert manage("bookings").status_code == manage("booking", {"open": True}).status_code == 501
    assert public.get(f"/sites/{SITE}/booking").status_code == 501


def asked(monkeypatch, rules, request="토요일 10시 수업 8명 24시간 전", reason=None):
    from workers.ai import sessions as reader

    sent = []

    def ask(system, message, check, stopped, kind, seconds):
        sent.append(json.loads(message))
        text = json.dumps({"rules": rules, "reason": reason}, ensure_ascii=False)
        return check(json.dumps({"stopReason": "end_turn", "output": {"message": {"content": [{"text": text}]}}}).encode())

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 2, 11, 0, tzinfo=tz)  # a Saturday

    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setattr(reader.provider, "ask", ask)
    monkeypatch.setattr(reader, "datetime", Clock)
    return manage("booking/proposal", {"request": request}), sent


RULE = {"title": "수업", "from": "2027-01-02", "until": "2027-01-31", "weekdays": ["토"], "except": [],
        "start": "10:00", "end": "12:00", "capacity": 8, "closeHours": None, "cancelHours": 24}


def test_proposal_works_out_the_dates_and_stores_nothing(monkeypatch):
    reply, sent = asked(monkeypatch, [RULE | {"except": ["2027-01-16"]}])
    made = reply.json()["sessions"]
    # Today at 10 has passed.
    assert [s["startsAt"] for s in made] == [f"2027-01-{d}T10:00:00+09:00" for d in ("09", "23", "30")]
    assert made[0] == {"title": "수업", "startsAt": "2027-01-09T10:00:00+09:00", "endsAt": "2027-01-09T12:00:00+09:00",
                       "capacity": 8, "closesAt": None, "cancelUntil": "2027-01-08T10:00:00+09:00"}
    assert reply.json()["reason"] is None
    assert sent[0]["today"] == "2027-01-02 토요일" and sent[0]["calendar"][3] == "2027-01-05 화요일"
    assert manage("booking/sessions").json() == []


def test_proposal_skips_sessions_already_closed_for_booking(monkeypatch):
    daily = RULE | {"weekdays": [], "until": "2027-01-05", "closeHours": 24}
    reply, _ = asked(monkeypatch, [daily])
    made, reason = reply.json()["sessions"], reply.json()["reason"]
    assert [s["startsAt"][:10] for s in made] == ["2027-01-04", "2027-01-05"]
    assert reason == "예약 마감이 이미 지난 시간 1개는 뺐어요."


def test_proposal_leaves_unsaid_values_empty(monkeypatch):
    unsaid = RULE | {"title": "", "end": None, "capacity": 20, "until": None, "cancelHours": None}
    reply, _ = asked(monkeypatch, [unsaid])
    made = reply.json()["sessions"]
    assert len(made) == 3 and "4주" in reply.json()["reason"]
    assert {(s["title"], s["endsAt"], s["capacity"], s["cancelUntil"]) for s in made} == {("", None, None, None)}


@pytest.mark.parametrize("change, count, note", [
    ({"from": "2027-01-05", "until": "2027-01-05", "weekdays": [], "start": "22:00", "end": "01:00"}, 1, None),
    ({"weekdays": [], "until": "2027-03-31"}, 0, "60개"),
    ({"until": "2028-12-31"}, 0, "60개"),
    ({"from": "2026-01-01", "until": "2026-02-01"}, 0, "남은 시간이 없어요"),
])
def test_proposal_handles_nights_long_and_past_ranges(monkeypatch, change, count, note):
    reply, _ = asked(monkeypatch, [RULE | change])
    made, reason = reply.json()["sessions"], reply.json()["reason"]
    assert len(made) == count and (note in reason if note else reason is None)
    if made:
        assert made[0]["endsAt"] == "2027-01-06T01:00:00+09:00"


@pytest.mark.parametrize("change", [
    {"title": "3기 수업"}, {"start": None}, {"weekdays": ["Sat"]}, {"until": "2027-01-01"}, {"extra": 1}, {"capacity": 0},
])
def test_unusable_proposals_are_refused(monkeypatch, change):
    with pytest.raises(ValueError):
        from workers.ai import sessions as reader

        monkeypatch.setenv("GRIGO_AI_MODE", "openai")

        def ask(system, message, check, stopped, kind, seconds):
            text = json.dumps({"rules": [RULE | change], "reason": None})
            return check(json.dumps({"stopReason": "end_turn", "output": {"message": {"content": [{"text": text}]}}}).encode())

        monkeypatch.setattr(reader.provider, "ask", ask)
        reader.write_sessions("토요일 10시 수업 8명")


def test_proposal_failures_and_limits(monkeypatch):
    assert manage("booking/proposal", {"request": "mock:fail"}).status_code == 502
    assert manage("booking/proposal", {"request": "x"}, owner="b").status_code == 403
    assert manage("booking/proposal", {"request": "x"}, site="b").status_code == 403
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    assert [manage("booking/proposal", {"request": "x"}).status_code for _ in range(2)] == [200, 429]
