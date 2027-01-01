from datetime import UTC, datetime

import jobs
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from main import app
from packages.local import db


@pytest.fixture(autouse=True)
def clear_limits(monkeypatch):
    for name in ("GRIGO_DAILY_JOB_LIMIT", "GRIGO_DAILY_TOTAL_JOB_LIMIT", "GRIGO_TEAM_USER_IDS"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("mode", ["openai", "real", "cli"])
def test_unrestricted_oauth_with_live_ai_needs_both_limits_before_recovery(monkeypatch, mode):
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_AI_MODE", mode)
    calls = []
    monkeypatch.setattr(jobs, "recover_loop", lambda *_: calls.append(True))

    for key in ("GRIGO_DAILY_JOB_LIMIT", "GRIGO_DAILY_TOTAL_JOB_LIMIT"):
        with pytest.raises(RuntimeError, match=key), TestClient(app):
            pass
        assert not calls
        monkeypatch.setenv(key, "1")
    with TestClient(app):
        pass
    assert calls == [True]


@pytest.mark.parametrize("team", ["", "approved-account"])
def test_team_mode_has_no_implied_daily_cap(monkeypatch, team):
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", team)
    assert jobs.generation_limits() == (None, None)
    monkeypatch.setenv("GRIGO_DAILY_TOTAL_JOB_LIMIT", "bad")
    with db() as conn, pytest.raises(HTTPException) as rejected:
        jobs.consume_generation(conn, "founder-a")
    assert rejected.value.status_code == 503


def test_service_count_combines_existing_categories_and_rolls_over_at_kst_midnight(monkeypatch):
    now = datetime(2027, 1, 1, 14, 59, tzinfo=UTC)

    class Clock:
        @staticmethod
        def now(zone):
            return now.astimezone(zone)

    monkeypatch.setattr(jobs, "datetime", Clock)
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    with db() as conn:
        jobs.consume_generation(conn, "one", "-questions")
        jobs.consume_generation(conn, "one", "-forms")
        # Turning on the shared cap during the day counts the old version's rows.
        monkeypatch.setenv("GRIGO_DAILY_TOTAL_JOB_LIMIT", "3")
        jobs.consume_generation(conn, "one")
        with pytest.raises(HTTPException) as capped:
            jobs.consume_generation(conn, "two")
        assert capped.value.status_code == 429
        now = datetime(2027, 1, 1, 15, 0, tzinfo=UTC)
        jobs.consume_generation(conn, "two")
        assert conn.execute("SELECT count(*) FROM records WHERE kind='daily-job-count'").fetchone()[0] == 4


def test_daily_limit_counts_new_requests_but_not_idempotent_retries(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    path = "/v1/sites/founder-a/generations"
    client = TestClient(app)

    def post(key, prompt="test"):
        return client.post(path, json={"prompt": prompt}, headers={
            "Authorization": "Bearer dev-a", "Idempotency-Key": key,
        })

    first = post("first")
    retry = post("first")
    assert first.status_code == retry.status_code == 202
    assert first.json()["jobId"] == retry.json()["jobId"]
    assert post("first", "different").status_code == 409
    assert post("second").status_code == 429


def test_invalid_limit_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "bad")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    response = TestClient(app).post(
        "/v1/sites/founder-a/generations", json={"prompt": "test"},
        headers={"Authorization": "Bearer dev-a", "Idempotency-Key": "key"},
    )
    assert response.status_code == 503


def test_edits_share_the_generation_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    client = TestClient(app)
    base = "/v1/sites/founder-a/generations"
    headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": "create"}
    created = client.post(base, json={"prompt": "test"}, headers=headers)
    job = client.get(base + "/" + created.json()["jobId"], headers=headers).json()
    headers["Idempotency-Key"] = "edit"
    response = client.post(base + "/" + job["jobId"] + "/edits", headers=headers,
                           json={"revision": job["revision"], "spec": job["spec"], "request": "change"})
    assert response.status_code == 429
