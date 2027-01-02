import asyncio
import json
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from threading import Barrier, Event
from types import SimpleNamespace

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
    """Accepted jobs never run."""
    monkeypatch.setattr(BackgroundTasks, "add_task", lambda *args, **kwargs: None)
    monkeypatch.setattr(jobs, "POOL", SimpleNamespace(submit=lambda *args: Future()))
    monkeypatch.setattr(jobs, "WORKING", set())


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
    with db() as c:
        jobs.release_lease(c, "founder-a", source)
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
    assert post("three").status_code == 429
    with db() as c:
        jobs.release_lease(c, "founder-a", first)
    start("three")


@pytest.mark.parametrize("lease", ["valid", "expired", "expired-and-pruned"])
def test_cancel_during_model_call_holds_one_of_two_slots_until_return(monkeypatch, lease):
    """Exercise the real worker and cancellation path with a delayed provider."""
    entered = {key: Event() for key in ("first", "second")}
    release = {key: Event() for key in entered}
    calls = []

    def generate(prompt, **kwargs):
        calls.append(prompt)
        if prompt in entered:
            entered[prompt].set()
            assert release[prompt].wait(30)
        return A["spec"]

    monkeypatch.setattr(provider, "generate", generate)
    with ThreadPoolExecutor(2) as pool:
        try:
            first = pool.submit(start, "one", prompt="first")
            assert entered["first"].wait(10)
            with db() as c:
                job, = get(c, "founder-a", "running-jobs", "current")
            cancel(job)
            assert control.get(f"{path}/{job}").json()["errorCode"] == "CANCELLED"
            second = pool.submit(start, "two", prompt="second")
            assert entered["second"].wait(10)
            if lease != "valid":
                # The model still has not returned. Simulate a missed heartbeat,
                # including another process cleaning up the expired lease.
                with db() as c:
                    put(c, "founder-a", "job-lease", job, time.time() - 1)
                    if lease == "expired-and-pruned":
                        jobs.current(c, "founder-a", job)
                        ids = get(c, "founder-a", "running-jobs", "current")
                        put(c, "founder-a", "running-jobs", "current", [i for i in ids if i != job])
                with db() as c:
                    jobs.claim(c, "independent", "other")
                with pytest.raises(HTTPException) as error, db() as c:
                    jobs.claim(c, "also-owned", "other", ["also-owned", "founder-a"])
                assert error.value.detail == "CANCELLED_JOBS_DRAINING"
                # Two local calls plus one remote lease, without counting
                # the second local call twice for its valid lease.
                with monkeypatch.context() as patch:
                    patch.setattr(jobs, "JOBS", 3)
                    with db() as c:
                        jobs.claim(c, "independent", "free")
                    with pytest.raises(HTTPException) as error, db() as c:
                        put(c, "remote", "job-lease", "third", time.time() + 60)
                        jobs.claim(c, "independent", "busy")
                    assert error.value.status_code == 429
            denied = post("three", prompt="third")
            assert denied.status_code == 429
            assert denied.json()["detail"] == "CANCELLED_JOBS_DRAINING"
            assert calls == ["first", "second"]

            release["first"].set()
            assert first.result(timeout=10) == job
            assert control.get(f"{path}/{job}").json()["errorCode"] == "CANCELLED"
            assert not second.done()
            start("three", prompt="third")
            assert calls == ["first", "second", "third"]
        finally:
            for gate in release.values():
                gate.set()
        second.result(timeout=10)


def test_legacy_expired_jobs_free_slots(paused):
    ids = start("one"), start("two")
    assert post("three").status_code == 429
    with db() as c:
        for job in ids:
            # Jobs from before durable inputs keep their former timeout behavior.
            jobs.discard_input(c, "founder-a", job)
            record = get(c, "founder-a", "job", job)
            record["startedAt"] = time.time() - 131
            put(c, "founder-a", "job", job, record)
    with db() as c:
        for job in ids:
            put(c, "founder-a", "job-lease", job, time.time() - 1)
    start("three")
    start("four")


def test_rejection_preserves_daily_quota(paused, monkeypatch):
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "3")
    first, second = start("one"), start("two")
    assert post("blocked").status_code == 429
    cancel(first)
    with db() as c:
        jobs.release_lease(c, "founder-a", first)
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


def test_every_accepted_job_starts_at_once(monkeypatch):
    full, release = Barrier(jobs.JOBS + 1), Event()

    def finish(site, job):
        full.wait(5)
        assert release.wait(5)

    monkeypatch.setattr(jobs, "finish", finish)
    try:
        for i in range(jobs.JOBS):
            with jobs.accepting(BackgroundTasks()) as (c, start_job):
                jobs.claim(c, f"founder-{i}", str(i))
                start_job(f"founder-{i}", str(i))
        full.wait(5)
        with pytest.raises(HTTPException) as error, db() as c:
            jobs.claim(c, "founder-late", "late")
        assert error.value.status_code == 429
    finally:
        running = set(jobs.WORKING)
        release.set()
    assert all(job.exception() is None for job in wait(running, 5).done)
    assert len(running) == jobs.JOBS and not jobs.WORKING


def test_full_service_rejects_before_accepting(monkeypatch):
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "2")
    source = start("one")
    # Finished jobs, failed ones included, give their thread back. A replay takes none.
    assert start("one") == source and not jobs.WORKING
    monkeypatch.setattr(jobs, "WORKING", {Future() for _ in range(jobs.JOBS)})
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


@pytest.mark.parametrize("ending", ["cancel API", "request dropped", "answer not sent"])
def test_job_holds_its_thread_until_done(monkeypatch, ending):
    started, release = Event(), Event()

    def slow(*args):
        started.set()
        assert release.wait(5)

    monkeypatch.setattr(jobs, "finish", slow)

    async def broken(scope, receive, send):
        async def lost(message):
            raise OSError("test")

        await app(scope, receive, lost if ending == "answer not sent" else send)

    async def check():
        transport = httpx.ASGITransport(app=broken)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", headers=auth
        ) as client:
            request = client.post(
                path, json=dict(prompt=A["prompt"]), headers={"Idempotency-Key": "one"}
            )
            task = asyncio.create_task(request)
            assert await asyncio.to_thread(started.wait, 5)
            if ending == "cancel API":
                with db() as c:
                    (row,) = c.execute("SELECT data FROM records WHERE kind='job'").fetchone()
                await asyncio.to_thread(cancel, json.loads(row)["jobId"])
            elif ending == "request dropped":
                task.cancel()
                await asyncio.wait([task], timeout=5)
            else:
                with pytest.raises(OSError):
                    await task
            assert len(jobs.WORKING) == 1
            running = set(jobs.WORKING)
            release.set()
            assert await asyncio.to_thread(lambda: not wait(running, 5).not_done)
            await asyncio.wait([task], timeout=5)
        assert not jobs.WORKING

    try:
        asyncio.run(check())
    finally:
        release.set()
