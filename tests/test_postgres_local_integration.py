"""Opt-in integration tests against a disposable schema on a local database."""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4

import jobs
import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from main import app
from psycopg import sql
from psycopg.conninfo import make_conninfo
from runtime import app as runtime_app

from infra.smoke.check_postgres_connection import validate_dsn
from packages.local import db, get, once, put
from packages.sitespec import A


@pytest.fixture
def postgres(monkeypatch):
    base = os.getenv("GRIGO_POSTGRES_INTEGRATION_URL")
    if not base:
        pytest.skip("Set GRIGO_POSTGRES_INTEGRATION_URL to a disposable local test DB")
    validate_dsn(base, local=True)
    schema = "grigo_test_" + uuid4().hex
    with psycopg.connect(base, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    monkeypatch.setenv("GRIGO_STORAGE", "postgres-test")
    monkeypatch.setenv("GRIGO_TEST_POSTGRES_URL", make_conninfo(base, options=f"-csearch_path={schema}"))
    try:
        yield
    finally:
        with psycopg.connect(base, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_concurrent_idempotency_and_rollback(postgres):
    barrier = Barrier(2)
    creations = []

    def submit(_):
        barrier.wait(timeout=10)
        with db() as conn:
            def create(key):
                creations.append(key)
                put(conn, "site-a", "draft", key, {"value": 1})
                return key
            return once(conn, "site-a", "job", "same", {"prompt": "hi"}, create)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, range(2)))
    assert results[0] == results[1]
    assert len(creations) == 1
    with pytest.raises(HTTPException) as error, db() as conn:
        once(conn, "site-a", "job", "same", {"prompt": "changed"}, lambda _: None)
    assert error.value.status_code == 409
    with pytest.raises(RuntimeError), db() as conn:
        put(conn, "site-a", "draft", "rollback", 1)
        raise RuntimeError("rollback")
    with db() as conn:
        assert get(conn, "site-a", "draft", "rollback") is None
        assert get(conn, "site-b", "draft", results[0]) is None


def test_generation_quota_and_login_api(postgres, monkeypatch):
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    with TestClient(app) as client:
        start = client.get("/v1/auth/google/start", follow_redirects=False)
        callback = urlsplit(start.headers["location"])
        assert client.get(callback.path + "?" + callback.query, follow_redirects=False).status_code == 307
        assert client.get("/v1/auth/me").json()["siteId"] == "founder-a"
        path = "/v1/sites/founder-a/generations"
        first = client.post(path, json={"prompt": "test"}, headers={"Idempotency-Key": "one"})
        retry = client.post(path, json={"prompt": "test"}, headers={"Idempotency-Key": "one"})
        blocked = client.post(path, json={"prompt": "test"}, headers={"Idempotency-Key": "two"})
        assert first.status_code == retry.status_code == 202
        assert first.json()["jobId"] == retry.json()["jobId"]
        assert blocked.status_code == 429


def test_publish_is_visible_to_runtime(postgres, monkeypatch):
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT", raising=False)
    headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": "first"}
    with TestClient(app) as control, TestClient(runtime_app) as runtime:
        base = "/v1/sites/founder-a"
        created = control.post(base + "/generations", headers=headers, json={"prompt": A["prompt"]})
        assert created.status_code == 202
        job = control.get(base + "/generations/" + created.json()["jobId"], headers=headers).json()
        job.pop("status")
        headers["Idempotency-Key"] = "publish"
        published = control.post(base + "/releases", headers=headers, json=job)
        assert published.status_code == 202
        assert runtime.get("/sites/founder-a").json()["spec"] == job["spec"]


def test_concurrent_generation_limit(postgres, monkeypatch):
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    monkeypatch.setattr(jobs, "finish", lambda *args, **kwargs: None)
    barrier = Barrier(2)
    with TestClient(app) as client:
        def submit(key):
            barrier.wait(timeout=10)
            return client.post(
                "/v1/sites/founder-a/generations", json={"prompt": "test"},
                headers={"Authorization": "Bearer dev-a", "Idempotency-Key": key},
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(submit, ("one", "two")))
    assert sorted(statuses) == [202, 429]
