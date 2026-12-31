import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock

import anyio
import httpx
import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient

import jobs
from main import app
from packages.local import db, get, put
from packages.sitespec import A
from workers.ai import provider

auth = {"Authorization": "Bearer dev-a"}
control = TestClient(app, headers=auth)
path = "/v1/sites/founder-a/generations"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT", raising=False)
    monkeypatch.delenv("GRIGO_ROLE", raising=False)


@pytest.fixture
def paused(monkeypatch):
    monkeypatch.setattr(BackgroundTasks, "add_task", lambda *args, **kwargs: None)


def post(key, prompt=A["prompt"], source=None):
    url, body = path, dict(prompt=prompt)
    if source:
        url += f"/{source}/edits"
        body = dict(revision=1, spec=A["spec"], request="짧게")
    return control.post(url, json=body, headers={"Idempotency-Key": key})


def start(key, **kwargs):
    response = post(key, **kwargs)
    assert response.status_code == 202
    return response.json()["jobId"]


def cancel(job):
    assert control.post(f"{path}/{job}/cancel").json()["errorCode"] == "CANCELLED"


def test_third_generation_creates_no_job(paused):
    first, second = start("one"), start("two")
    assert post("three").status_code == 429
    with db() as c:
        rows = c.execute("SELECT data FROM records WHERE kind='job'")
        assert sorted(json.loads(row)["jobId"] for (row,) in rows) == sorted([first, second])


@pytest.mark.parametrize("keys, codes", [("abc", [202, 202, 429]), ("aaa", [202] * 3)])
def test_requests_at_the_same_time(paused, keys, codes):
    barrier = Barrier(3)

    def send(key):
        barrier.wait(5)
        return post(key)

    with ThreadPoolExecutor(3) as pool:
        responses = list(pool.map(send, keys))
    assert sorted(r.status_code for r in responses) == codes
    ids = {r.json()["jobId"] for r in responses if r.status_code == 202}
    assert len(ids) == len(set(keys[:2]))
    with db() as c:
        assert c.execute("SELECT COUNT(*) FROM records WHERE kind='job'").fetchone() == (len(ids),)


def test_edits_share_generation_limit(paused):
    source = start("draft")
    jobs.finish("founder-a", source, A["prompt"], None, 0)
    start("one", source=source)
    start("two", source=source)
    assert post("three", source=source).status_code == 429
    assert post("new").status_code == 429


def test_replay_at_capacity(paused):
    first = start("one")
    start("two")
    assert start("one") == first


@pytest.mark.parametrize("outcome", ["succeeded", "failed", "cancelled"])
def test_slot_reopens(paused, outcome):
    prompt = "mock:fail" if outcome == "failed" else A["prompt"]
    first = start("one", prompt=prompt)
    start("two")
    assert post("three").status_code == 429
    if outcome == "cancelled":
        cancel(first)
    else:
        jobs.finish("founder-a", first, prompt, None, 0)
        assert control.get(f"{path}/{first}").json()["status"] == outcome
    start("three")


def test_expired_jobs_free_slots(paused):
    ids = start("one"), start("two")
    assert post("three").status_code == 429
    with db() as c:
        for job in ids:
            record = get(c, "founder-a", "job", job)
            record["startedAt"] = time.time() - 131
            put(c, "founder-a", "job", job, record)
    start("three")
    start("four")


def test_rejection_preserves_daily_quota(paused, monkeypatch):
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "3")
    first, second = start("one"), start("two")
    assert post("blocked").status_code == 429
    cancel(first)
    start("three")
    cancel(second)
    assert post("four").status_code == 429


def test_site_limits_are_independent(paused):
    start("one")
    start("two")
    for job in ("b1", "b2"):
        with db() as c:
            jobs.claim(c, "founder-b", job)
            record = dict(jobId=job, status="running", startedAt=time.time())
            put(c, "founder-b", "job", job, record)
    with pytest.raises(HTTPException) as error, db() as c:
        jobs.claim(c, "founder-b", "b3")
    assert error.value.status_code == 429


def test_generation_does_not_block_status(monkeypatch):
    started, release = Event(), Event()

    def slow(prompt, **kwargs):
        started.set()
        release.wait(12)
        return A["spec"]

    monkeypatch.setattr(provider, "generate", slow)

    async def check():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", headers=auth
        ) as client:
            limiter = anyio.to_thread.current_default_thread_limiter()
            previous = limiter.total_tokens
            limiter.total_tokens = 1
            request = client.post(
                path, json=dict(prompt=A["prompt"]), headers={"Idempotency-Key": "one"}
            )
            task = asyncio.create_task(request)
            try:
                assert await asyncio.to_thread(started.wait, 5)
                with db() as c:
                    row = c.execute("SELECT data FROM records WHERE kind='job'").fetchone()
                    job = json.loads(row[0])["jobId"]
                response = await asyncio.wait_for(client.get(f"{path}/{job}"), 5)
                assert response.status_code == 200
                assert response.json()["status"] == "running"
                # A stopping server waits for open requests, so this one must cover the job.
                assert not task.done()
            finally:
                release.set()
                limiter.total_tokens = previous
                await task

    asyncio.run(check())


def test_run_limits_concurrency_to_twenty(monkeypatch):
    lock, full, overflow, release = Lock(), Event(), Event(), Event()
    active = peak = completed = 0

    def finish(job):
        nonlocal active, peak, completed
        with lock:
            active += 1
            peak = max(peak, active)
            if active == 20:
                full.set()
            if active > 20:
                overflow.set()
        assert release.wait(2)
        with lock:
            active -= 1
            completed += 1

    monkeypatch.setattr(jobs, "finish", finish)
    monkeypatch.setattr(jobs, "WORKING", [None] * 25)

    async def unblock():
        try:
            assert await asyncio.to_thread(full.wait, 1.5)
            assert not await asyncio.to_thread(overflow.wait, 0.25)
        finally:
            release.set()

    async def check():
        tasks = asyncio.gather(*(jobs.run(i) for i in range(25)), unblock())
        await asyncio.wait_for(tasks, 3)
        assert (peak, completed) == (20, 25)
        assert not jobs.WORKING

    asyncio.run(check())


def test_full_service_rejects_before_accepting(monkeypatch):
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "2")
    source = start("one")
    # Finished jobs, failed ones included, give their thread back. A replay takes none.
    assert start("one") == source and not jobs.WORKING
    monkeypatch.setattr(jobs, "WORKING", [None] * jobs.JOBS)
    assert post("two").status_code == 429
    assert post("edit", source=source).status_code == 429
    assert start("one") == source
    with db() as c:
        assert c.execute("SELECT COUNT(*) FROM records WHERE kind='job'").fetchone() == (1,)
    jobs.WORKING.pop()
    # The rejected requests used none of the daily limit.
    start("two")
    assert len(jobs.WORKING) == jobs.JOBS - 1


def test_failures_give_the_thread_back(monkeypatch):
    def broken(*args):
        raise RuntimeError("test")

    monkeypatch.setattr(jobs, "finish", broken)
    with pytest.raises(RuntimeError):
        post("crash")
    monkeypatch.setattr(jobs, "once", broken)
    with pytest.raises(RuntimeError):
        post("not stored")
    assert not jobs.WORKING


def test_cancelled_job_holds_its_thread(monkeypatch):
    started, release = Event(), Event()

    def slow(*args):
        started.set()
        assert release.wait(5)

    monkeypatch.setattr(jobs, "finish", slow)
    with ThreadPoolExecutor(1) as pool:
        waiting = pool.submit(post, "one")
        try:
            assert started.wait(5)
            with db() as c:
                (row,) = c.execute("SELECT data FROM records WHERE kind='job'").fetchone()
            cancel(json.loads(row)["jobId"])
            assert len(jobs.WORKING) == 1
        finally:
            release.set()
        assert waiting.result(5).status_code == 202
    assert not jobs.WORKING
