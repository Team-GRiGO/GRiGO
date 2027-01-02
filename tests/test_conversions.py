import json
from datetime import UTC, datetime, timedelta
from time import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime
from test_admin import ACCOUNTS, enter, login

from packages import conversions, local, modules, oauth
from packages.sitespec import A

URL = "/v1/admin/conversions"
AT = datetime(2026, 12, 31, 15, tzinfo=UTC)  # 2027-01-01 00:00 KST
TICK = timedelta(microseconds=1)
WEEK = timedelta(hours=168)
NAME, EMAIL, IDENTITY, PROMPT = "Alice Kim", "alice@example.test", "provider-identity-", "secret prompt"
KINDS = {"conversion-since", "login-start", "login-success",
         "conversion-account", "first-login", "first-generation"}
DAY = {"period": "custom", "start": "2027-01-01", "end": "2027-01-02"}


@pytest.fixture(autouse=True)
def clock(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_STUDIO_ORIGIN", "https://studio.example.test")
    monkeypatch.setenv("GRIGO_ADMIN_ACCOUNTS", ", ".join(ACCOUNTS))
    monkeypatch.setenv("GRIGO_CONVERSIONS", "1")
    monkeypatch.setenv("GRIGO_FORWARDED_HOPS", "1")
    modules.RECENT.clear()
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    for name in ("GRIGO_STORAGE", "GRIGO_SPLIT_DB_TEST", "GRIGO_ADMIN_AUTH_MODE", "GRIGO_DAILY_JOB_LIMIT", "GRIGO_TEAM_USER_IDS",
                 "GRIGO_FOUNDER_A_USER_ID", "GRIGO_FOUNDER_B_USER_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(oauth, "authorize", lambda provider, state, founder: f"/?state={state}")
    monkeypatch.setattr(oauth, "exchange", lambda provider, code, *_: (IDENTITY + code, NAME, None))
    frozen = SimpleNamespace(at=AT)
    monkeypatch.setattr(conversions, "now", lambda: frozen.at)
    return frozen


def browser(target=app):
    return TestClient(target, base_url="https://control.example.test", follow_redirects=False)


def start(client, entry="landing"):
    sent = client.get("/v1/auth/google/start", params={"entry": entry} if entry else {})
    return parse_qs(urlsplit(sent.headers["location"]).query)["state"][0]


def finish(client, state, who="one", **params):
    return client.get("/v1/auth/google/callback", params={"state": state, "code": who} | params)


def sign_in(client, who="one", entry="landing"):
    assert "loginError" not in finish(client, start(client, entry), who).headers["location"]
    return client.get("/v1/auth/me").json()["userId"]


def site_of(client):
    return client.post("/v1/auth/site").json()["siteId"]


def post(client, path, body, key="go"):
    return client.post(f"/v1/sites/{site_of(client)}/{path}", json=body, headers={"Idempotency-Key": key})


def generate(client, key="go"):
    return post(client, "generations", {"prompt": PROMPT}, key).status_code


def report(**params):
    with pytest.MonkeyPatch.context() as patch, TestClient(app) as operator:
        patch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")  # the operators' local login needs it
        assert enter(operator, "eyes").status_code == 200
        result = operator.get(URL, params=params or DAY)
        assert result.status_code == 200
        return result.json()


def first(**params):
    counts = report(**params)["firstGenerationAccepted"]
    return tuple(counts[name] for name in ("accounts", "accepted", "observing", "expired", "unknown"))


def logins(**params):
    counts = report(**params)["login"]
    return tuple(counts[name] for name in ("started", "succeeded", "pending", "rate", "status"))


def forget():
    """Leave the account as if it had signed in before counting began."""
    with local.db() as conn:
        conn.execute("DELETE FROM records WHERE kind IN ('conversion-account','first-login','first-generation')")


def test_login_rate(clock):
    assert report() | {"asOf": None} == {
        "asOf": None, "recording": True, "since": "2026-12-31T15:00:00Z",
        "start": "2027-01-01T00:00:00+09:00", "end": "2027-01-02T00:00:00+09:00",
        "login": {"started": 0, "succeeded": 0, "pending": 0, "rate": None, "status": "none"},
        "firstGenerationAccepted": {"accounts": 0, "accepted": 0, "observing": 0, "expired": 0,
                            "unknown": 0, "rate": None, "status": "none"},
    }
    client = browser()
    start(client)
    state = start(client)
    finish(client, state)
    assert finish(client, state).status_code == 400  # duplicate callback
    sign_in(browser(), "two", entry=None)
    with browser(runtime) as visitor:
        sent = visitor.get("/auth/google/start", params={"entry": "landing"})
        assert visitor.get(sent.headers["location"]).status_code == 307
    clock.at = AT + timedelta(seconds=300) - TICK
    assert logins() == (2, 1, 1, 0.5, "observing")
    clock.at = AT + timedelta(seconds=300)
    assert logins() == (2, 1, 0, 0.5, "observing")  # the day can still bring more
    clock.at = AT + timedelta(days=1)
    assert logins() == (2, 1, 0, 0.5, "final")
    clock.at = AT + timedelta(seconds=300)
    assert report()["since"] == "2026-12-31T15:00:00Z"
    sign_in(client)  # every login is its own attempt
    assert logins()[:2] == (3, 2)


@pytest.mark.parametrize("failure", [{"error": "access_denied"}, {"error": "server_error"}, {}])
def test_unfinished_login_is_not_a_success(monkeypatch, failure):
    def refuse(*_):
        raise oauth.HTTPException(502)

    monkeypatch.setattr(oauth, "exchange", refuse)
    client = browser()
    finish(client, start(client), **failure)
    assert logins()[:2] == (1, 0)
    assert first() == (0, 0, 0, 0, 0)


@pytest.mark.parametrize("started, days", [
    (AT - TICK, (1, 0)), (AT, (0, 1)), (AT + timedelta(days=1) - TICK, (0, 1)), (AT + timedelta(days=1), (0, 0)),
])
def test_login_counts_on_its_start_in_korea(clock, started, days):
    clock.at = started
    client = browser()
    state = start(client)
    clock.at += timedelta(minutes=2)
    finish(client, state)
    before = {"period": "custom", "start": "2026-12-31", "end": "2027-01-01"}
    assert tuple(logins(**period)[1] for period in (before, DAY)) == days


@pytest.mark.parametrize("success, days", [(AT - TICK, (1, 0)), (AT, (0, 1))])
def test_account_counts_on_its_login_success(clock, success, days):
    clock.at = success
    sign_in(browser())
    before = {"period": "custom", "start": "2026-12-31", "end": "2027-01-01"}
    assert tuple(first(**period)[0] for period in (before, DAY)) == days


@pytest.mark.parametrize("late, counts, rate", [
    (timedelta(0), (1, 1, 0, 0, 0), 1.0), (TICK, (1, 0, 0, 1, 0), 0.0),
])
def test_deadline_is_168_hours_from_the_first_login(clock, late, counts, rate):
    client = browser()
    sign_in(client)
    clock.at = AT + timedelta(days=3)
    sign_in(client)
    clock.at = AT + WEEK
    assert first() == (1, 0, 1, 0, 0)
    assert report()["firstGenerationAccepted"]["status"] == "observing"
    clock.at += late
    assert generate(client) == 202
    result = report()["firstGenerationAccepted"]
    assert first() == counts and (result["rate"], result["status"]) == (rate, "final")
    assert first(period="month") == counts


def test_only_an_accepted_generation_converts(clock, monkeypatch):
    client = browser()
    sign_in(client)
    for name, value, code in (("GRIGO_DAILY_JOB_LIMIT", "0", 429), ("GRIGO_DAILY_JOB_LIMIT", "bad", 503)):
        monkeypatch.setenv(name, value)
        assert generate(client) == code
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT")
    assert post(client, "questions", {"prompt": PROMPT}).status_code == 200
    assert first() == (1, 0, 1, 0, 0)
    assert generate(client) == 202
    with local.db() as conn:  # only the edit below may convert again
        conn.execute("DELETE FROM records WHERE kind='first-generation'")
    draft = client.get(f"/v1/sites/{site_of(client)}/draft").json()
    body = {"revision": draft["revision"], "spec": draft["spec"], "request": "새 제목"}
    assert post(client, f"generations/{draft['jobId']}/edits", body, "edit").status_code == 202
    assert first() == (1, 0, 1, 0, 0)


def test_replay_and_later_generations_keep_the_first_time(clock):
    client = browser()
    user = sign_in(client)
    for key in ("go", "go", "again"):
        assert generate(client, key) == 202
        clock.at += WEEK
    with local.db() as conn:
        assert local.get(conn, "*", "first-generation", user) == conversions.stamp(AT)
    assert first() == (1, 1, 0, 0, 0)


@pytest.mark.parametrize("end", ["cancelled", "failed"])
def test_accepted_then_stopped_still_converts(monkeypatch, end):
    import jobs

    client = browser()
    sign_in(client)
    if end == "cancelled":
        monkeypatch.setattr(jobs, "finish", lambda *args: None)
    else:
        monkeypatch.setenv("GRIGO_ROLE", "be1")
        monkeypatch.setattr(jobs, "A", {**A, "spec": {}})
    sent = post(client, "generations", {"prompt": PROMPT})
    path = f"generations/{sent.json()['jobId']}"
    if end == "cancelled":
        assert post(client, path + "/cancel", {}).status_code == 200
    assert client.get(f"/v1/sites/{site_of(client)}/{path}").json()["status"] == "failed"
    assert first() == (1, 1, 0, 0, 0)


def test_accounts_sharing_a_demo_site_count_separately(monkeypatch):
    clients = {who: browser() for who in ("one", "two")}
    users = [sign_in(client, who) for who, client in clients.items()]
    monkeypatch.setenv("GRIGO_FOUNDER_A_USER_ID", ",".join(users))
    assert generate(clients["one"]) == 202
    assert first() == (2, 1, 1, 0, 0)
    forget()  # jobs on the shared site prove nothing about either account
    for who, client in clients.items():
        sign_in(client, who)
    assert first() == (0, 0, 0, 0, 2)


@pytest.mark.parametrize("made, counts", [(False, (0, 0, 0, 0, 1)), (True, (0, 0, 0, 0, 0))])
def test_account_from_before_counting(made, counts):
    client = browser()
    sign_in(client)
    if made:
        assert generate(client) == 202
    forget()
    sign_in(client, entry=None)  # proves nothing about earlier history
    sign_in(client)
    sign_in(client)
    assert first() == counts


def test_history_is_known_from_an_ineligible_first_login(clock, monkeypatch):
    client = browser()
    sign_in(client, entry=None)
    assert first() == (0, 0, 0, 0, 0)
    sign_in(client)
    assert first() == (1, 0, 1, 0, 0)
    made = browser()
    sign_in(made, "made", entry=None)
    assert generate(made) == 202
    sign_in(made, "made")
    assert first() == (1, 0, 1, 0, 0)
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", "")
    later = browser()
    user = sign_in(later, "later")
    assert first() == (1, 0, 1, 0, 0)
    for slots in (("A", "B"), ("B",)):  # conflicting sites, then only the one without generation
        for slot in slots:
            monkeypatch.setenv(f"GRIGO_FOUNDER_{slot}_USER_ID", user)
        sign_in(later, "later")
        assert first() == (1, 0, 1, 0, 0)
        for slot in slots:
            monkeypatch.delenv(f"GRIGO_FOUNDER_{slot}_USER_ID")
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", user)
    sign_in(later, "later")
    assert first() == (2, 0, 2, 0, 0)


def test_all_converted_is_not_final_before_the_period_ends(clock):
    client = browser()
    sign_in(client)
    assert generate(client) == 202
    for at, status in ((AT, "observing"), (AT + timedelta(days=1), "final")):
        clock.at = at
        result = report()["firstGenerationAccepted"]
        assert (result["rate"], result["status"]) == (1, status)


def test_start_keeps_one_lasting_row_and_survives_a_slow_exchange(monkeypatch):
    client = browser()
    state = start(client)
    with local.db() as conn:
        kinds = [kind for (kind,) in conn.execute("SELECT kind FROM records ORDER BY kind")]
    assert kinds == ["conversion-since", "login-start"]
    later = time() + 299

    def slow(provider, code, *_):
        monkeypatch.setattr("packages.login.time", lambda: later + 30)
        return IDENTITY + code, NAME, None

    monkeypatch.setattr("packages.login.time", lambda: later)
    monkeypatch.setattr(oauth, "exchange", slow)
    assert "loginError" not in finish(client, state).headers["location"]
    assert logins()[:2] == (1, 1)


def test_lost_generation_record_is_still_history(monkeypatch):
    client = browser()
    sign_in(client, entry=None)
    with monkeypatch.context() as patch:
        patch.setattr(conversions, "since", lambda *_: 1 / 0)
        assert generate(client) == 202
    sign_in(client)
    assert first() == (0, 0, 0, 0, 0)


@pytest.mark.parametrize("target, path", [(app, "/v1/auth"), (runtime, "/auth")])
def test_unknown_entry_still_signs_in(target, path):
    assert browser(target).get(path + "/google/start?entry=other").status_code == 307
    assert logins()[0] == 0


@pytest.mark.parametrize("site, job, accounts", [
    ("founder-a", False, 1), ("founder-a", True, 0), ("founder-b", False, 0),
])
def test_mock_accounts(monkeypatch, site, job, accounts):
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    with TestClient(app, follow_redirects=False) as client:
        if job:
            made = client.post(
                "/v1/sites/founder-a/generations", json={"prompt": PROMPT},
                headers={"Authorization": "Bearer dev-a", "Idempotency-Key": "go"},
            )
            assert made.status_code == 202
        for _ in range(2):
            sent = client.get(f"/v1/auth/google/start?entry=landing&mock_site={site}")
            assert client.get(sent.headers["location"]).status_code == 307
    assert first()[0] == accounts and logins()[:2] == (2, 2)
    with local.db() as conn:
        assert not conn.execute("SELECT 1 FROM records WHERE kind='first-generation'").fetchall()


def test_access(monkeypatch):
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    with TestClient(app) as client:
        assert client.get(URL).status_code == 401
        login(client)
        assert client.get(URL).status_code == 401
        assert enter(client, "eyes").status_code == 200
        assert client.get(URL).status_code == 200
        for query in (
            "period=custom", "period=custom&start=2027-01-01",
            "period=custom&start=2027-01-01&end=2027-02-02",
            "period=custom&start=2027-01-01&end=2027-01-01",
            "period=custom&start=1999-12-31&end=2000-01-01",
            "period=custom&start=2027-02-30&end=2027-03-01",
            "start=2027-01-01", "period=month&end=2027-01-01", "period=year",
        ):
            assert client.get(f"{URL}?{query}").status_code == 422, query


def test_queries_use_the_primary_key():
    with local.db() as conn:
        for query, values in ((conversions.LOGINS, 3), (conversions.ACCOUNTS, 2)):
            plan = conn.execute("EXPLAIN QUERY PLAN " + query, ("x",) * values).fetchall()
            assert len(plan) == 2 and all("SEARCH" in step[-1] for step in plan)
            assert "id>? AND id<?" in plan[0][-1]


@pytest.mark.parametrize("value", [None, "0", "true"])
def test_off_records_nothing(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("GRIGO_CONVERSIONS")
    else:
        monkeypatch.setenv("GRIGO_CONVERSIONS", value)
    client = browser()
    state = start(client)
    with local.db() as conn:
        assert not conn.execute("SELECT 1 FROM logins WHERE kind='landing'").fetchall()
    assert "loginError" not in finish(client, state).headers["location"]
    assert generate(client) == 202
    result = report()
    assert (result["recording"], result["since"]) == (False, None)
    assert logins() == (0, 0, 0, None, "none") and first() == (0, 0, 0, 0, 0)
    with local.db() as conn:
        kinds = {kind for (kind,) in conn.execute("SELECT kind FROM records")}
    assert "job" in kinds and not kinds & KINDS


def test_turning_off_keeps_earlier_records(monkeypatch):
    client = browser()
    sign_in(client)
    assert generate(client) == 202
    monkeypatch.delenv("GRIGO_CONVERSIONS")
    sign_in(browser(), "two")
    result = report()
    assert (result["recording"], result["since"]) == (False, "2026-12-31T15:00:00Z")
    assert logins()[:2] == (1, 1) and first() == (1, 1, 0, 0, 0)


def saved_starts():
    with local.db() as conn:
        return tuple(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE kind=?", (kind,)).fetchone()[0]
                     for table, kind in (("records", "login-start"), ("logins", "landing")))


def test_starts_over_the_address_limit_sign_in_unrecorded(monkeypatch, caplog):
    client = browser()
    client.headers["X-Forwarded-For"] = "203.0.113.7"
    for _ in range(20):
        start(client)
    sign_in(client)
    assert saved_starts() == (20, 20) and logins()[:2] == (20, 0) and first() == (0, 0, 0, 0, 0)
    other = browser()
    other.headers["X-Forwarded-For"] = "203.0.113.7, 198.51.100.9"  # only the proxy's entry counts
    sign_in(other, "two")
    assert saved_starts() == (21, 21) and logins()[:2] == (21, 1)
    monkeypatch.setattr(modules, "WINDOW", 0)
    start(client)
    assert saved_starts() == (22, 22)
    with local.db() as conn:
        stored = str([conn.execute(f"SELECT * FROM {table}").fetchall() for table in ("records", "logins")])
    for address in ("203.0.113.7", "198.51.100.9"):
        assert address not in stored + caplog.text


def test_daily_limit_starts_again_at_korean_midnight(clock, monkeypatch, caplog):
    monkeypatch.setattr(conversions, "DAILY_STARTS", 2)
    client = browser()
    clock.at = AT + timedelta(days=1) - TICK
    for _ in range(3):
        start(client)
    kept = len(next(iter(modules.RECENT.values())))
    sign_in(client)
    assert saved_starts() == (2, 2) and kept == 2 and logins()[:2] == (2, 0)
    assert caplog.text.count("daily login start limit reached") == 1
    clock.at += TICK
    start(client)
    assert saved_starts() == (3, 3)


def test_real_login_without_the_visitor_address_records_nothing(monkeypatch):
    monkeypatch.delenv("GRIGO_FORWARDED_HOPS")
    client = browser()
    sign_in(client)
    assert generate(client) == 202
    with local.db() as conn:
        kinds = {kind for (kind,) in conn.execute("SELECT kind FROM records")}
    assert "job" in kinds and not kinds & KINDS and saved_starts() == (0, 0)
    assert report()["recording"] is True  # mock login, which report() uses, needs no address
    monkeypatch.setattr(conversions, "real_login", lambda founder: founder)
    assert report()["recording"] is False


@pytest.mark.parametrize("fail", [False, True])
def test_recording_failure_and_privacy(monkeypatch, caplog, fail):
    def broken(conn, _):
        conn.execute("INSERT INTO records VALUES('*','half-saved','x','null')")
        raise RuntimeError(EMAIL)

    with monkeypatch.context() as patch:
        if fail:
            patch.setattr(conversions, "since", broken)
        client = browser()
        sign_in(client)
        assert generate(client) == 202
    assert caplog.text.count("conversion not saved: RuntimeError") == (3 if fail else 0)
    assert first() == ((0, 0, 0, 0, 0) if fail else (1, 1, 0, 0, 0))
    with local.db() as conn:
        stored = conn.execute("SELECT site, kind, id, data FROM records").fetchall()
    mine = [row for row in stored if row[1] in KINDS]
    assert {row[1] for row in mine} == ({"conversion-since"} if fail else KINDS)
    assert "half-saved" not in {row[1] for row in stored}
    for value in (NAME, EMAIL, IDENTITY, PROMPT):
        assert value not in caplog.text
        assert value not in str([(*key, json.loads(data)) for *key, data in mine])
