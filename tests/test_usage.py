import json
import sqlite3
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from subprocess import CompletedProcess
from time import monotonic
from urllib.error import URLError
from uuid import uuid4

import pytest
import test_ai_provider
from fastapi.testclient import TestClient
from main import app
from test_admin import ACCOUNTS, enter, login
from test_ai_provider import (
    BAD_FIELD,
    BLOCK,
    KEY,
    LEAK,
    PAGE,
    PROMPT,
    VALID,
    response,
    token_lines,
    usage_reply,
)

from packages import costs, local, usage
from workers.ai import provider

network = test_ai_provider.network
fake_model = test_ai_provider.real
URL = "/v1/admin/usage"
JOB = "a" * 32
AT = datetime(2026, 12, 31, 15, tzinfo=UTC)
CALLED = AT + timedelta(seconds=3)  # not AT: a time taken again elsewhere must show
TICK = timedelta(microseconds=1)
FIELDS = {
    "siteId", "taskId", "jobId", "kind", "model", "startedAt", "attemptId", "order", "result",
    "input", "cacheRead", "cacheWrite", "output", "latencyMs", "usage_status",
}


class Clock:
    @staticmethod
    def now(tz):
        return CALLED.astimezone(tz)


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    monkeypatch.setattr(usage, "now", lambda: AT)
    monkeypatch.setattr(provider, "datetime", Clock)


@pytest.fixture
def api(monkeypatch):
    monkeypatch.delenv("GRIGO_ADMIN_AUTH_MODE", raising=False)
    monkeypatch.setenv("GRIGO_ADMIN_ACCOUNTS", ", ".join(ACCOUNTS))
    with TestClient(app) as browser:
        assert enter(browser, "eyes").status_code == 200
        yield browser


def record(at=AT, **fields):
    return {
        "siteId": "founder-a", "taskId": JOB, "jobId": None, "kind": "generate", "model": "fake",
        "startedAt": usage.stamp(at), "attemptId": uuid4().hex, "order": 1,
    } | fields


def refuse(monkeypatch, *failing):
    """Refuse these uses of the usage database, counted from 1."""
    uses = []

    def db(**wait):
        uses.append(1)
        if len(uses) in failing:
            raise sqlite3.OperationalError(LEAK)
        return local.db(**wait)

    monkeypatch.setattr(usage, "db", db)


def reject(raw):
    raise ValueError


def detail(api, task=JOB):
    response = api.get(URL + "/calls", params={"taskId": task})
    assert response.status_code == 200
    return response.json()["calls"]


def test_attempts(api, fake_model, caplog):
    caplog.set_level("INFO")
    fake_model[1].extend([
        usage_reply(BAD_FIELD, inputTokens=500, cacheReadInputTokens=400, outputTokens=100),
        usage_reply(VALID, inputTokens=700, cacheReadInputTokens=0, outputTokens=300),
        URLError(LEAK),
    ])
    with provider.usage_task(JOB, "founder-a"):
        assert provider.generate(PROMPT) == PAGE
        with pytest.raises(RuntimeError, match="provider call failed"):
            provider.ask("", PROMPT, json.loads, lambda: False, "other")
    calls = detail(api)
    logs = token_lines(caplog)
    assert [call["order"] for call in calls] == [1, 2, 3]
    assert [call["result"] for call in calls] == ["invalid", "ok", "error"]
    assert [call["status"] for call in calls] == ["confirmed", "confirmed", "unknown"]
    assert [call["latencyMs"] for call in calls] == [int(log["latency_ms"]) for log in logs]
    assert [datetime.fromisoformat(call["startedAt"]) for call in calls] == [
        datetime.fromisoformat(log["started_at"]) for log in logs
    ] == [CALLED] * 3
    with local.db() as conn:
        stored = conn.execute("SELECT site, kind, id, data FROM records").fetchall()
    # Stored JSON escapes Korean, so search the decoded text.
    readable = str([(*key, json.loads(data)) for *key, data in stored])
    for value in (KEY, PROMPT, BLOCK["text"], LEAK, "provider call failed"):
        assert value not in readable
    rows = [json.loads(data) for _, kind, _, data in stored if kind == "ai-call"]
    keys = [usage.stamp(CALLED) + "-" + row["attemptId"] for row in rows]
    assert sorted(stored) == sorted([
        ("*", "ai-call-since", "current", json.dumps(usage.stamp(AT))),
        *(("*", "ai-call", key, json.dumps(row)) for key, row in zip(keys, rows, strict=True)),
        *((JOB, "ai-task-call", key, "null") for key in keys),
    ])
    assert all(row.keys() == FIELDS for row in rows)
    assert all(row["siteId"] == "founder-a" and row["jobId"] == JOB for row in rows)
    usage.save(rows[0])
    usage.save({name: rows[0][name] for name in record()})  # a late start
    payload = api.get(URL).json()
    total = payload["total"]
    assert total == {
        "tokens": {"input": 1600, "cacheRead": 400, "cacheWrite": 0, "output": 400, "total": 2000},
        "cost": {"usd": 0, "krw": 0, "unpriced": 3},
        "tasks": 1, "calls": 3, "unconfirmed": 1, "running": 0,
    }
    for field, count in total["tokens"].items():
        assert sum(group["tokens"][field] for group in payload["kinds"]) == count
    assert sum(group["calls"] for group in payload["kinds"]) == total["calls"]
    assert detail(api) == calls


def priced(counts=(12_000, 4_000, 7_000, 1_000), at=AT, **fields):
    counts = dict(zip(usage.TOKENS, counts, strict=True))
    return record(at, model="gpt-6.1-terra", result="ok", usage_status="confirmed") | counts | fields


@pytest.mark.parametrize("counts, usd", [
    ((12_000, 4_000, 7_000, 1_000), "0.01495"),
    ((272_000, 100_000, 72_000, 1_000), "0.2"),
    ((272_001, 100_000, 72_000, 1_000), "0.397502"),  # twice 0.195001, and 1.5 times 0.005
    ((0, 0, 0, 0), "0"),
])
def test_cost(counts, usd):
    assert costs.cost(priced(counts)) == {"usd": Decimal(usd), "krw": Decimal(usd) * Decimal("1334.80")}


@pytest.mark.parametrize("call", [
    *(priced(**{name: None}) for name in usage.TOKENS),
    priced(model="claude-cli"), priced((10, 6, 5, 1)),
])
def test_no_cost(call):
    assert costs.cost(call) is None


def test_rate_of_the_korean_day(monkeypatch):
    past = [priced(at=AT - timedelta(days=days)) for days in (400, 1, 0)]  # AT is midnight in Korea
    before = [costs.cost(call) for call in past]
    later = {"date": "2027-01-02", "krw": Decimal(2000)}
    monkeypatch.setattr(costs, "RATES", [later, *costs.RATES])
    assert [costs.cost(call) for call in past] == before
    day = AT + timedelta(days=1)
    krw = [costs.cost(priced(at=at))["krw"] for at in (day - TICK, day)]
    assert krw == [Decimal("19.95526"), Decimal("29.9")]


def test_cost_totals(api):
    for call in (
        priced(), priced(result="error", kind="edit", siteId=None),
        priced(cacheWrite=None, at=AT + TICK), priced(model="other", at=AT - TICK),
        record(model="gpt-6.1-terra"),  # still running
    ):
        usage.save(call)
    params = {"period": "custom", "start": "2026-12-31", "end": "2027-01-02"}
    payload = api.get(URL, params=params).json()
    assert payload["total"]["cost"] == {"usd": 0.0299, "krw": 39.91052, "unpriced": 2}
    assert payload["total"]["running"] == 1
    for name in ("kinds", "days", "sites"):
        assert len(payload[name]) == 2
        for field, value in payload["total"]["cost"].items():
            assert sum(row["cost"][field] for row in payload[name]) == pytest.approx(value)
    found = api.get(URL + "/calls", params={"taskId": JOB}).json()
    one = {"usd": 0.01495, "krw": 19.95526}
    assert sorted((call["cost"] for call in found["calls"]), key=str) == [None] * 3 + [one] * 2
    assert found["cost"] == payload["total"]["cost"]
    assert found["basis"] == payload["basis"]
    [price], [rate] = payload["basis"].values()
    assert (price["model"], price["input"], price["cacheRead"], price["date"]) == (
        "gpt-6.1-terra", 1, 0.05, "2027-01-02",
    )
    assert (rate["krw"], rate["date"]) == (1334.8, "2026-12-31")


def test_partial_refusal_timeout_and_task_lookup(api, fake_model, caplog):
    caplog.set_level("INFO")
    fake_model[1].extend([
        lambda: response("", "guardrail_intervened"),
        usage_reply('{"pageType":"none"}', outputTokens=8),
        TimeoutError(LEAK),
    ])
    with provider.usage_task(site_id="founder-b"):
        with pytest.raises(provider.NotPageRequest):
            provider.generate(PROMPT)
        with pytest.raises(provider.GenerationTimeout):
            provider.generate(PROMPT)
    task = token_lines(caplog)[0]["task_id"]
    refusal, partial, timeout = detail(api, task)
    assert (refusal["result"], refusal["status"]) == ("refused", "partial")
    assert (partial["result"], partial["status"], partial["output"], partial["input"]) == (
        "not_page", "partial", 8, None,
    )
    assert (timeout["result"], timeout["status"]) == ("timeout", "unknown")
    total = api.get(URL).json()["total"]
    assert total["tokens"]["total"] == 10 and total["unconfirmed"] == 3


def test_korean_boundaries(api):
    for at in (AT - TICK, AT, AT + TICK, AT + timedelta(days=1) - TICK, AT + timedelta(days=1)):
        usage.save(record(at))
    today = api.get(URL).json()
    assert today["start"] == "2027-01-01T00:00:00+09:00"
    assert today["end"] == "2027-01-02T00:00:00+09:00"
    assert today["total"]["calls"] == 3
    assert [day["date"] for day in today["days"]] == ["2027-01-01"]
    month = api.get(URL, params={"period": "month"}).json()
    assert month["end"] == "2027-02-01T00:00:00+09:00"
    assert month["total"]["calls"] == 4
    december = api.get(URL, params={"period": "custom", "start": "2026-12-01", "end": "2027-01-01"})
    assert december.status_code == 200 and december.json()["total"]["calls"] == 1
    with local.db() as conn:
        plan = conn.execute("EXPLAIN QUERY PLAN " + usage.PERIOD, (usage.stamp(AT), "z")).fetchall()
    assert "SEARCH" in plan[0][-1] and "id>? AND id<?" in plan[0][-1]


@pytest.mark.parametrize("query", [
    "period=custom", "period=custom&start=2027-01-01", "period=custom&end=2027-01-01",
    "period=custom&start=2027-01-01&end=2027-02-02",
    "period=custom&start=2027-01-01&end=2027-01-01",
    "period=custom&start=2027-01-02&end=2027-01-01",
    "period=custom&start=1999-12-31&end=2000-01-01",
    "period=custom&start=9999-12-31&end=10000-01-01",
    "period=custom&start=2027-02-30&end=2027-03-01",
    "start=2027-01-01", "period=month&end=2027-01-01", "period=year",
])
def test_bad_period(api, query):
    assert api.get(URL + "?" + query).status_code == 422


def test_since_and_running(api, monkeypatch):
    with local.db() as conn:
        row = conn.execute("SELECT kind, data FROM records").fetchall()
        assert row == [("ai-call-since", json.dumps(usage.stamp(AT)))]
    monkeypatch.setattr(usage, "now", lambda: AT + timedelta(minutes=10) - TICK)
    assert api.get(URL).json()["since"] == "2026-12-31T15:00:00Z"
    assert detail(api) == []
    usage.save(record())
    assert detail(api)[0]["status"] == "running"
    assert api.get(URL).json()["total"]["running"] == 1
    monkeypatch.setattr(usage, "now", lambda: AT + timedelta(minutes=10))
    assert detail(api)[0]["status"] == "unknown"
    assert api.get(URL).json()["total"]["unconfirmed"] == 1


def test_access(monkeypatch):
    monkeypatch.delenv("GRIGO_ADMIN_AUTH_MODE", raising=False)
    monkeypatch.setenv("GRIGO_ADMIN_ACCOUNTS", ", ".join(ACCOUNTS))
    with TestClient(app) as browser:
        paths = (URL, URL + "/calls?taskId=" + JOB)
        assert [browser.get(path).status_code for path in paths] == [401, 401]
        login(browser)
        assert [browser.get(path).status_code for path in paths] == [401, 401]
        assert enter(browser, "eyes").status_code == 200
        assert [browser.get(path).status_code for path in paths] == [200, 200]
        assert browser.get(URL + "/calls?taskId=bad").status_code == 422


@pytest.mark.parametrize("failing", [(1,), (2,), (1, 2)], ids=["start", "result", "both"])
def test_refused_saves_are_filled_in(api, fake_model, monkeypatch, caplog, failing):
    refuse(monkeypatch, *failing)
    fake_model[1].append(usage_reply(VALID, inputTokens=7, cacheReadInputTokens=0, outputTokens=3))
    with provider.usage_task(JOB):
        assert provider.generate(PROMPT) == PAGE
    assert caplog.text.count("token usage not saved: OperationalError") == len(failing)
    assert LEAK not in caplog.text
    total = api.get(URL).json()["total"]
    assert (total["calls"], total["tokens"]["total"], total["unconfirmed"]) == (1, 10, 0)
    assert [(call["result"], call["status"]) for call in detail(api)] == [("ok", "confirmed")]
    assert usage.waiting == {}


def test_late_start_waits_behind_the_result():
    start = record()
    with local.db():
        for row in (start | {"result": "ok"}, start):
            with pytest.raises(sqlite3.OperationalError):
                usage.save(row)
    _, [row] = usage.task(JOB)
    assert row["result"] == "ok"


def test_since_covers_refused_saves():
    with local.db(), pytest.raises(sqlite3.OperationalError):
        usage.save(record(AT - TICK))
    usage.save(record())
    assert usage.period(AT - TICK, AT + TICK)[0] == AT - TICK


def test_since_is_the_earliest_server_start(api, monkeypatch):
    """One server stores its start at AT; another began before it but could not save then."""
    began = AT - timedelta(minutes=5)
    call = record(began + TICK)
    monkeypatch.setattr(usage, "now", lambda: began)
    with local.db():
        for save in (usage.start, lambda: usage.save(call)):
            with pytest.raises(sqlite3.OperationalError):
                save()
    with local.db() as conn:
        assert local.get(conn, "*", "ai-call-since", "current") == usage.stamp(AT)
    assert datetime.fromisoformat(api.get(URL).json()["since"]) == began
    counting, [row] = usage.period(began, AT)
    assert counting == began and row["startedAt"] == call["startedAt"]


def test_since_is_not_after_a_waiting_call(api, monkeypatch):
    began = AT - timedelta(minutes=5)
    with local.db(), pytest.raises(sqlite3.OperationalError):
        usage.save(record(began))
    monkeypatch.setattr(usage, "started", AT)
    assert usage.period(began, AT)[0] == began


def test_since_survives_a_restart(api, monkeypatch):
    def rewritten(*args):
        raise AssertionError("since was written again")

    monkeypatch.setattr(usage, "put", rewritten)
    for time in (AT, AT + timedelta(minutes=5)):
        monkeypatch.setattr(usage, "now", lambda time=time: time)
        usage.start()
        assert api.get(URL).json()["since"] == "2026-12-31T15:00:00Z"


def test_result_during_a_flush_is_kept(monkeypatch):
    start = record()

    @contextmanager
    def busy(wait=None):
        with local.db(wait=wait) as conn:
            yield conn
            monkeypatch.setattr(usage, "db", local.db)
            with pytest.raises(sqlite3.OperationalError):  # the start is not committed yet
                usage.save(start | {"result": "ok"})

    monkeypatch.setattr(usage, "db", busy)
    usage.save(start)
    _, [row] = usage.task(JOB)
    assert row["result"] == "ok"


def test_shutdown_stores_the_rest(monkeypatch, caplog):
    with ExitStack() as locked, ExitStack() as server:
        server.enter_context(TestClient(app))
        locked.enter_context(local.db())
        with pytest.raises(sqlite3.OperationalError):
            usage.save(record())
        server.pop_all().close()
    assert caplog.text.count("token usage not saved: OperationalError") == 1
    with TestClient(app):
        pass
    with local.db() as conn:
        assert conn.execute("SELECT count(*) FROM records WHERE kind='ai-call'").fetchone() == (1,)
    refuse(monkeypatch, 1, 2)
    with TestClient(app):
        pass
    assert caplog.text.count("token usage not saved: OperationalError") == 2  # only the startup


def test_cache_counts_without_an_input_count(api, fake_model):
    fake_model[1].append(usage_reply(VALID, cacheReadInputTokens=5, outputTokens=1))
    with provider.usage_task(JOB):
        provider.generate(PROMPT)
    total = api.get(URL).json()["total"]
    assert total["tokens"] == {
        "input": 5, "cacheRead": 5, "cacheWrite": 0, "output": 1, "total": 6,
    }
    assert total["unconfirmed"] == 1
    [call] = detail(api)
    assert (call["input"], call["cacheRead"], call["status"]) == (None, 5, "partial")


def test_locked_database(fake_model, caplog):
    fake_model[1].append(VALID)
    with local.db():
        start = monotonic()
        assert provider.generate(PROMPT) == PAGE
        assert monotonic() - start < 3
    assert caplog.text.count("token usage not saved: OperationalError") == 2
    _, [row] = usage.period(AT, AT + timedelta(days=1))
    assert row["result"] == "ok"


@pytest.mark.parametrize("failure, error, message", [
    (URLError(LEAK), RuntimeError, "provider call failed"),
    (TimeoutError(LEAK), provider.GenerationTimeout, "provider timeout"),
])
def test_save_failure_keeps_provider_error(fake_model, monkeypatch, caplog, failure, error, message):
    def broken(row):
        raise OSError(LEAK)

    monkeypatch.setattr(usage, "save", broken)
    fake_model[1].append(failure)
    with pytest.raises(error, match=message):
        provider.generate(PROMPT)
    assert caplog.text.count("token usage not saved: OSError") == 2


def test_slow_save_leaves_retry_time(fake_model, monkeypatch, caplog):
    caplog.set_level("INFO")
    clock = [0]
    monkeypatch.setattr(provider, "monotonic", lambda: clock[0])

    def spend(seconds, text=""):
        clock[0] += seconds
        return BytesIO(text.encode())

    monkeypatch.setattr(usage, "save", lambda row: spend(10))
    fake_model[1].extend([lambda: spend(2, "no"), lambda: spend(2, "{}")])
    assert provider.ask("", PROMPT, json.loads, lambda: False, "other", seconds=5) == {}
    assert [timeout for _, timeout in fake_model[0]] == [5, 3]  # only the model's 2 s are gone
    assert [log["latency_ms"] for log in token_lines(caplog)] == ["2000", "2000"]
    fake_model[1].append(lambda: spend(6, "no"))  # the model itself still runs out of time
    with pytest.raises(provider.GenerationTimeout):
        provider.ask("", PROMPT, json.loads, lambda: False, "other", seconds=5)


def test_failed_second_stop_check_keeps_the_work(api, fake_model, monkeypatch, caplog):
    clock, checks = [0], []
    monkeypatch.setattr(provider, "monotonic", lambda: clock[0])

    def stopped():
        checks.append(1)
        if len(checks) % 2 == 0:  # the check after the start is saved: the DB stays locked
            clock[0] += 10
            raise sqlite3.OperationalError(LEAK)
        return False

    def reply(text):
        clock[0] += 2
        return BytesIO(text.encode())

    fake_model[1].extend([lambda: reply("no"), lambda: reply("{}")])
    with provider.usage_task(JOB):
        assert provider.ask("", PROMPT, json.loads, stopped, "other", seconds=5) == {}
    assert [timeout for _, timeout in fake_model[0]] == [5, 3]  # waiting for the DB is not counted
    assert [call["result"] for call in detail(api)] == ["invalid", "ok"]
    assert LEAK not in caplog.text


def test_start_runs_once(monkeypatch):
    start, calls = usage.start, []
    monkeypatch.setattr(usage, "start", lambda: (calls.append(1), start()))
    with TestClient(app):
        assert calls == [1]


def test_since_after_locked_start(fake_model, monkeypatch, caplog):
    """Startup and the start of a call are not saved; an operator reads before the result is."""
    save, seen = usage.save, []

    def no_start(row):
        if "result" not in row:
            raise OSError
        save(row)

    def reply():
        seen.append(usage.period(AT, AT + timedelta(days=1)))
        return response(VALID)

    with ExitStack() as server:
        with local.db():
            server.enter_context(TestClient(app))
        assert "token usage not saved: OperationalError" in caplog.text
        monkeypatch.setattr(usage, "now", lambda: AT + timedelta(minutes=5))
        monkeypatch.setattr(usage, "save", no_start)
        fake_model[1].append(reply)
        assert provider.generate(PROMPT) == PAGE
        counting, [row] = usage.period(AT, AT + timedelta(days=1))
    assert seen == [(AT, [])] and counting == AT
    assert row["startedAt"] == usage.stamp(CALLED)


def test_openai_model_arn(api, fake_model, monkeypatch, caplog):
    caplog.set_level("INFO")
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.delenv("GRIGO_OPENAI_SECRET_ARN", raising=False)
    monkeypatch.setenv(
        "GRIGO_AI_MODEL", "arn:aws:bedrock:ap-northeast-2:123456789012:application-inference-profile/p1"
    )
    fake_model[1].append(URLError(LEAK))
    with provider.usage_task(JOB), pytest.raises(RuntimeError):
        provider.generate(PROMPT)
    assert [call["model"] for call in detail(api)] == ["p1"]
    assert "123456789012" not in caplog.text


def test_default_wait(monkeypatch):
    timeouts = []
    connect = sqlite3.connect

    def observed(*args, timeout):
        timeouts.append(timeout)
        return connect(*args, timeout=timeout)

    monkeypatch.setattr(sqlite3, "connect", observed)
    monkeypatch.delenv("GRIGO_PUBLISH_STACK", raising=False)
    with local.db():
        pass
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "1")
    usage.save(record())
    usage.period(AT, AT + TICK)
    usage.task(JOB)
    assert timeouts == [5, 0.5, 30, 30]  # reading waits like everything else


@pytest.mark.parametrize("sent", [0, 1], ids=["first", "retry"])
@pytest.mark.parametrize("mode", ["real", "openai", "cli"])
def test_cancelled_while_start_is_saved(api, fake_model, monkeypatch, caplog, mode, sent):
    caplog.set_level("INFO")
    monkeypatch.setenv("GRIGO_AI_MODE", mode)
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.delenv("GRIGO_OPENAI_SECRET_ARN", raising=False)
    monkeypatch.setattr(provider.shutil, "which", lambda name: name)
    requests, cancelled, save = [], [], usage.save
    text = {"type": "output_text", "text": "no"}
    reply = json.dumps({"status": "completed", "output": [{"type": "message", "content": [text]}]})

    def cancel_after(row):
        save(row)
        if "result" not in row and row["order"] > sent:
            cancelled.append(True)

    monkeypatch.setattr(usage, "save", cancel_after)
    monkeypatch.setattr(provider, "send", lambda *_: requests.append(1) or reply)
    monkeypatch.setattr(provider.subprocess, "run", lambda *_, **__: requests.append(1) or
                        CompletedProcess([], 0, test_ai_provider.cli_reply("no"), ""))
    with provider.usage_task(JOB), pytest.raises(RuntimeError, match="^stopped$"):
        provider.ask("", PROMPT, reject, lambda: bool(cancelled), "other")
    assert cancelled and len(requests) == sent
    payload = api.get(URL).json()
    assert (payload["total"]["calls"], payload["total"]["running"]) == (sent, 0)
    assert len(payload["kinds"]) == len(payload["days"]) == len(payload["sites"]) == sent
    assert len(detail(api)) == len(token_lines(caplog)) == sent
    with local.db() as conn:
        rows = [json.loads(data) for (data,) in conn.execute(
            "SELECT data FROM records WHERE kind='ai-call'")]
    assert sorted(row["result"] for row in rows) == ["invalid", "stopped"][1 - sent:]
    assert all(row.keys() == FIELDS for row in rows)  # older code can read them too


@pytest.mark.parametrize("failing", [(1,), (2,), (1, 2)], ids=["start", "stopped", "both"])
def test_cancelled_after_refused_save(api, fake_model, monkeypatch, failing):
    refuse(monkeypatch, *failing)
    answers = iter([False, True])
    with provider.usage_task(JOB), pytest.raises(RuntimeError, match="^stopped$"):
        provider.ask("", PROMPT, reject, lambda: next(answers), "other")
    assert fake_model[0] == [] and detail(api) == []
    payload = api.get(URL).json()
    assert payload["kinds"] == payload["days"] == payload["sites"] == []
    total = payload["total"]
    assert total["calls"] == total["tasks"] == total["running"] == total["unconfirmed"] == 0
    with local.db() as conn:
        [(data,)] = conn.execute("SELECT data FROM records WHERE kind='ai-call'").fetchall()
    assert json.loads(data)["result"] == "stopped"  # stored, not lost


def test_unsent_and_mock(api, fake_model, monkeypatch):
    monkeypatch.delenv("GRIGO_AI_MODEL")
    with pytest.raises(RuntimeError):
        provider.generate(PROMPT)
    monkeypatch.setenv("GRIGO_AI_MODE", "mock")
    provider.generate(PROMPT)
    assert api.get(URL).json()["total"]["calls"] == 0
    assert fake_model[0] == []


@pytest.mark.parametrize("sections", [False, True])
def test_site_context(api, fake_model, monkeypatch, caplog, sections):
    components = Path(__file__).resolve().parents[1] / "workers/ai/sections/components"
    if sections and not all((components / name).is_file() for name in ("build.py", "catalog.json")):
        pytest.skip("private components missing")
    caplog.set_level("INFO")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_SECTIONS", str(int(sections)))
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT", raising=False)
    site = "/v1/sites/founder-a/"
    auth = {"Authorization": "Bearer dev-a"}

    def post(path, key, body):
        return api.post(site + path, headers={**auth, "Idempotency-Key": key}, json=body)

    with monkeypatch.context() as mock:
        mock.setenv("GRIGO_AI_MODE", "mock")
        created = post("generations", "draft", {"prompt": PROMPT})
    source = created.json()["jobId"]
    draft = api.get(site + f"generations/{source}", headers=auth).json()
    fake_model[1].extend([URLError(LEAK) for _ in range(5)])
    assert post("questions", "question", {"prompt": PROMPT}).status_code == 502
    assert post("generations", "generate", {"prompt": PROMPT}).status_code == 202
    assert post(f"generations/{source}/edits", "edit", {
        "revision": draft["revision"], "spec": draft["spec"], "request": PROMPT,
    }).status_code == 202
    assert post("forms/proposal", "form", {"request": PROMPT, "spec": draft["spec"]}).status_code == 502
    assert api.get("/v1/sites/founder-b/reports/report-b-01/proposal",
                   headers={"Authorization": "Bearer dev-b"}).status_code == 200
    logs = token_lines(caplog)
    assert [log["kind"] for log in logs][1:3] == (
        ["sections", "sections-edit"] if sections else ["generate", "edit"]
    )
    for log, site_id in zip(logs, ["founder-a"] * 4 + ["founder-b"], strict=True):
        key = log["task_id"] if log["job_id"] == "unknown" else log["job_id"]
        [call] = detail(api, key)
        assert call["siteId"] == site_id and call["kind"] == log["kind"]
