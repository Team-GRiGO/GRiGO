import json
import os
import random
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import jobs
import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from main import app

from packages.job_runs import model_call, running
from packages.local import db, get, put
from packages.sitespec import A
from workers.ai import provider

SITE = "founder-a"
PATH = f"/v1/sites/{SITE}/generations"


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.delenv("GRIGO_ROLE", raising=False)
    monkeypatch.setattr(jobs, "WORKING", set())


def stored(job="recover", *, edit=None, files=(), asked=True):
    with db() as c:
        put(c, SITE, "job", job, {"jobId": job, "status": "running", "startedAt": 0})
        put(c, SITE, "running-jobs", "current", [job])
        put(c, SITE, "job-run", job, "old")
        put(c, SITE, "job-lease", job, time.time() - 1)
        jobs.save_input(c, SITE, job, A["prompt"], None, 0, edit, files, asked)
    return job


def pending(monkeypatch):
    calls = []

    def submit(*args):
        future = Future()
        calls.append((args, future))
        return future

    monkeypatch.setattr(jobs, "POOL", SimpleNamespace(submit=submit))
    return calls


def execute(queued):
    (function, *args), future = queued
    try:
        result = function(*args)
    except BaseException as error:
        future.set_exception(error)
        raise
    else:
        future.set_result(result)


def test_pending_release_leaves_recovery_to_the_active_port(tmp_path, monkeypatch):
    from packages import cutover

    marker = tmp_path / ".deploy-pending"
    marker.touch()
    monkeypatch.setattr(cutover, "DEPLOY_PENDING", marker)
    queue = pending(monkeypatch)
    job = stored()
    with db() as c:
        snapshot = get(c, SITE, "job-input", job)
    jobs.recover_jobs()
    assert not queue
    with db() as c:
        assert get(c, SITE, "job-run", job) == "old"
        assert get(c, SITE, "job-input", job) == snapshot
    marker.unlink()
    jobs.recover_jobs()
    jobs.recover_jobs()
    assert len(queue) == 1
    execute(queue[0])
    with db() as c:
        assert get(c, SITE, "draft", "current")["jobId"] == job


def test_recovery_keeps_id_inputs_and_quota(monkeypatch):
    queue = pending(monkeypatch)
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    monkeypatch.setenv("GRIGO_DAILY_TOTAL_JOB_LIMIT", "1")
    monkeypatch.setattr(BackgroundTasks, "add_task", lambda *a: None)
    client = TestClient(app, headers={"Authorization": "Bearer dev-a"})
    first = client.post(PATH, json={"prompt": A["prompt"], "asked": True},
                        headers={"Idempotency-Key": "same"})
    assert first.status_code == 202
    job = first.json()["jobId"]
    with db() as c:
        counts = c.execute("SELECT data FROM records WHERE kind='daily-job-count'").fetchall()
        put(c, SITE, "job-lease", job, time.time() - 1)
    # The old process and its in-memory futures have gone away.
    jobs.WORKING.clear()
    assert client.get(f"{PATH}/{job}").json()["status"] == "running"
    jobs.recover_jobs()
    jobs.recover_jobs()
    assert len(queue) == 2
    execute(queue[0])  # The former worker cannot save or release the new lease.
    with db() as c:
        assert get(c, SITE, "job", job)["status"] == "running"
        assert get(c, SITE, "job-lease", job) > time.time()
    execute(queue[1])
    assert client.get(f"{PATH}/{job}").json()["status"] == "succeeded"
    assert client.post(PATH, json={"prompt": A["prompt"], "asked": True},
                       headers={"Idempotency-Key": "same"}).json()["jobId"] == job
    with db() as c:
        assert c.execute("SELECT data FROM records WHERE kind='daily-job-count'").fetchall() == counts
        assert get(c, SITE, "draft", "current")["version"] == 1
        assert get(c, SITE, "job-input", job) is None


def test_edit_and_attachments_survive_recovery(monkeypatch):
    queue = pending(monkeypatch)
    change = {"spec": A["spec"], "request": "설명을 짧게", "selected": None}
    files = [("note.md", "첨부 내용"), ("photo.webp", b"\x00\xffimage")]
    job = stored(edit=change, files=files)
    jobs.recover_jobs()
    (_, _, site, recovered, _, _, _, edit, restored, asked), _ = queue[0]
    assert (site, recovered, edit, restored, asked) == (SITE, job, change, files, True)
    monkeypatch.setattr("workers.ai.edit.edit", lambda **kw: {"spec": kw["spec"], "reason": "수정"})
    execute(queue[0])
    with db() as c:
        assert get(c, SITE, "job", job)["status"] == "succeeded"


def test_recovery_does_not_restart_cancelled_or_live_jobs(monkeypatch):
    queue = pending(monkeypatch)
    stored("cancelled")
    stored("live")
    with db() as c:
        put(c, SITE, "job", "cancelled", {"jobId": "cancelled", "status": "failed", "errorCode": "CANCELLED"})
        put(c, SITE, "job-lease", "live", time.time() + 100)
    jobs.recover_jobs()
    assert queue == []
    with db() as c:
        assert get(c, SITE, "job-input", "cancelled") is None


def test_missed_heartbeat_waits_for_local_worker_exit_before_recovering(monkeypatch):
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    job = stored("e" * 32)
    started, release = Event(), Event()
    calls = []

    def stalled(rules, parts, seconds, used):
        calls.append(parts)
        provider.sending(used, "test-model")
        started.set()
        assert release.wait(15)
        used.update(input=20, cached=0, output=10)
        page = {"schemaVersion": 1, "pageType": "landing",
                "blocks": [{"id": "title", "type": "heading", "text": "복구 시험"}]}
        return json.dumps({"stopReason": "end_turn", "output": {
            "message": {"content": [{"text": json.dumps(page)}]}}}).encode()

    # Exercise the real provider adapter, intent journal and validation. Only
    # the boundary that would send an actual paid request is replaced.
    monkeypatch.setattr(provider, "openai", lambda tokens: stalled)
    jobs.recover_jobs()
    try:
        assert started.wait(5)
        worker, = jobs.WORKING
        with db() as c:
            put(c, SITE, "job-lease", job, time.time() - 1)
            assert jobs.current(c, SITE, job)["status"] == "running"
            assert get(c, SITE, "job-lease", job) is None
        jobs.recover_jobs()
        assert jobs.WORKING == {worker}
        with db() as c:
            assert get(c, SITE, "job-input", job)["recoveries"] == 1
    finally:
        release.set()
    worker.result(timeout=5)
    with db() as c:
        assert get(c, SITE, "job-call", job + ":1").get("reply")
        assert get(c, SITE, "job-lease", job) is None
        assert get(c, SITE, "job", job)["status"] == "running"
        assert get(c, SITE, "draft", "current") is None

    # An exited worker no longer blocks a saved input. The next sweep can
    # take it over once under the original job ID.
    queue = pending(monkeypatch)
    jobs.recover_jobs()
    jobs.recover_jobs()
    assert len(queue) == 1
    execute(queue[0])
    assert len(calls) == 1
    with db() as c:
        assert get(c, SITE, "job", job)["status"] == "succeeded"
        draft = get(c, SITE, "draft", "current")
        assert draft["version"] == 1 and draft["spec"]["blocks"][0]["text"] == "복구 시험"
        assert c.execute("SELECT COUNT(*) FROM records WHERE kind='ai-call'").fetchone() == (1,)
        assert get(c, SITE, "job-input", job) is None
        assert get(c, SITE, "job-call", job + ":1") is None


def test_two_recovery_workers_claim_once_and_respect_service_limit(monkeypatch):
    queue = pending(monkeypatch)
    stored()
    for i in range(jobs.JOBS):
        with db() as c:
            put(c, "other", "job-lease", str(i), time.time() + 100)
    jobs.recover_jobs()
    assert queue == []
    with db() as c:
        jobs.release_lease(c, "other", "0")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: jobs.recover_jobs(), range(2)))
    assert len(queue) == 1


def test_pending_recovery_reserves_capacity_before_new_requests(monkeypatch):
    queue = pending(monkeypatch)
    monkeypatch.setattr(jobs, "JOBS", 1)
    stored()
    with db() as c:
        with pytest.raises(jobs.HTTPException) as error:
            jobs.claim(c, "another-site", "new")
        assert error.value.status_code == 429
    jobs.recover_jobs()
    assert len(queue) == 1


def test_separate_processes_cannot_claim_same_recovery():
    stored()
    root = Path.cwd()
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, (
        root, root / "apps/control-api", root / "apps/runtime-api")))}
    code = """
from concurrent.futures import Future
from types import SimpleNamespace
import jobs
calls = []
def submit(*args):
    calls.append(args)
    return Future()
jobs.POOL = SimpleNamespace(submit=submit)
jobs.recover_jobs()
print(len(calls))
"""
    def recover(_):
        result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                                text=True, timeout=15, check=False)
        assert result.returncode == 0, result.stderr
        return int(result.stdout.strip())

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(recover, range(2))) == [0, 1]


def test_lifespan_drains_recovered_work(monkeypatch):
    stored()
    started, release, exiting = Event(), Event(), Event()

    def slow(*args):
        started.set()
        assert release.wait(10)

    def server():
        with TestClient(app):
            assert started.wait(5)
            exiting.set()

    monkeypatch.setattr(jobs, "finish", slow)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(server)
        try:
            assert exiting.wait(5)
            assert not future.done()
        finally:
            release.set()
        future.result(5)


def test_old_worker_cannot_overwrite_resumed_result(monkeypatch):
    queue = pending(monkeypatch)
    stored()
    # Simulate the original worker returning after its lease was taken over.
    with db() as c:
        put(c, SITE, "job-lease", "recover", time.time() + 60)
    started, release = Event(), Event()

    def slow(*a, **kw):
        started.set()
        assert release.wait(10)
        page = json.loads(json.dumps(A["spec"]))
        page["blocks"][0]["text"] = "old worker"
        return page

    monkeypatch.setattr(provider, "generate", slow)
    with ThreadPoolExecutor(1) as pool:
        old = pool.submit(jobs.run_owned, "old", SITE, "recover", A["prompt"], None, 0)
        try:
            assert started.wait(5)
            with db() as c:
                put(c, SITE, "job-lease", "recover", time.time() - 1)
            jobs.recover_jobs()
            with db() as c:
                token = get(c, SITE, "job-run", "recover")
            assert token != "old"
            release.set()
            old.result(5)
            with db() as c:
                assert get(c, SITE, "job", "recover")["status"] == "running"
                assert get(c, SITE, "draft", "current") is None
                assert get(c, SITE, "job-lease", "recover") > time.time()
        finally:
            release.set()
    monkeypatch.setattr(provider, "generate", lambda *a, **kw: A["spec"])
    execute(queue[0])
    with db() as c:
        assert get(c, SITE, "draft", "current")["spec"] == A["spec"]


@pytest.mark.parametrize("reply_saved", [True, False])
def test_model_checkpoint_reuses_reply_or_stops_unknown_send(monkeypatch, reply_saved):
    stored()
    with db() as c:
        put(c, SITE, "job-lease", "recover", time.time() + 60)
    calls = []

    def call(*args):
        calls.append(args)
        if not reply_saved:
            raise SystemExit("process died during model call")
        return b'{"answer":1}'

    def ask():
        return model_call(call, "rules", ["message"], 30, {}, tokens=10, kind="generate")

    with running(SITE, "recover", "old"):
        if reply_saved:
            assert ask() == b'{"answer":1}'
        else:
            with pytest.raises(SystemExit):
                ask()
    with running(SITE, "recover", "old"):
        if reply_saved:
            assert ask() == b'{"answer":1}'
        else:
            with pytest.raises(RuntimeError, match="model result unknown"):
                ask()
    assert len(calls) == 1
    if not reply_saved:
        with db() as c:
            assert get(c, SITE, "job-meta", "recover")["recovery"] == "MODEL_RESULT_UNKNOWN"


@pytest.mark.parametrize("reply_saved", [True, False])
def test_resumed_provider_job_never_sends_model_call_twice(monkeypatch, reply_saved):
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    job = stored("a" * 32)
    with db() as c:
        put(c, SITE, "job-lease", job, time.time() + 60)
    calls = []

    def call(rules, parts, seconds, used):
        calls.append(parts)
        provider.sending(used, "test-model")
        if not reply_saved:
            raise SystemExit("lost connection before reply")
        used.update(input=20, cached=0, output=10)
        page = {"schemaVersion": 1, "pageType": "landing",
                "blocks": [{"id": "title", "type": "heading", "text": "복구 시험"}]}
        return json.dumps({"stopReason": "end_turn", "output": {
            "message": {"content": [{"text": json.dumps(page)}]}}}).encode()

    monkeypatch.setattr(provider, "openai", lambda tokens: call)
    original = provider.generate

    def interrupted(*args, **kwargs):
        original(*args, **kwargs)
        raise SystemExit("lost process after saving model reply")

    monkeypatch.setattr(provider, "generate", interrupted)
    with pytest.raises(SystemExit):
        jobs.run_owned("old", SITE, job, A["prompt"], None, 0, None, (), True)
    monkeypatch.setattr(provider, "generate", original)
    queue = pending(monkeypatch)
    jobs.recover_jobs()
    execute(queue[0])
    assert len(calls) == 1
    with db() as c:
        result = get(c, SITE, "job", job)
        assert result["status"] == ("succeeded" if reply_saved else "failed")
        assert c.execute("SELECT COUNT(*) FROM records WHERE kind='ai-call'").fetchone() == (1,)
        if not reply_saved:
            assert get(c, SITE, "job-meta", job)["recovery"] == "MODEL_RESULT_UNKNOWN"
        assert get(c, SITE, "job-input", job) is None
        assert c.execute("SELECT COUNT(*) FROM records WHERE kind='job-call'").fetchone() == (0,)


@pytest.mark.parametrize("change", [
    "takeover", "revoked", "cancel", "blocked", "legacy", "missing", "changed", "completed",
])
def test_late_reply_never_recreates_or_replaces_an_unowned_checkpoint(change):
    job = stored()
    key = job + ":1"
    with db() as c:
        put(c, SITE, "job-lease", job, time.time() + 60)
    calls = []

    def send(*args):
        calls.append(1)
        if change == "cancel":
            jobs.cancel(SITE, job)
            return b"late"
        with db() as c:
            put(c, SITE, "job-lease", job, time.time() - 1)
            if change == "takeover":
                put(c, SITE, "job-run", job, "successor")
                put(c, SITE, "job-lease", job, time.time() + 60)
            elif change == "blocked":
                put(c, "*", "control", "ai", True)
            elif change in ("revoked", "legacy", "missing"):
                kind = {"revoked": "job-run", "legacy": "job-input", "missing": "job-call"}[change]
                c.execute("DELETE FROM records WHERE site=? AND kind=? AND id=?",
                          (SITE, kind, key if kind == "job-call" else job))
            elif change == "changed":
                put(c, SITE, "job-call", key, {"digest": "different"})
            elif change == "completed":
                original = get(c, SITE, "job-call", key)
                put(c, SITE, "job-call", key, {**original, "reply": "b2xk"})
        return b"late"

    def ask():
        return model_call(send, "rules", ["message"], 30, {}, tokens=10, kind="generate")

    with running(SITE, job, "old"), pytest.raises(RuntimeError, match="execution stopped"):
        ask()
    with db() as c:
        checkpoint = get(c, SITE, "job-call", key)
        assert (checkpoint or {}).get("reply") == ("b2xk" if change == "completed" else None)
        if change == "cancel":
            assert get(c, SITE, "job", job)["errorCode"] == "CANCELLED"
            assert checkpoint is None and get(c, SITE, "job-input", job) is None
        if change == "takeover":
            assert get(c, SITE, "job-run", job) == "successor"
            assert get(c, SITE, "job-lease", job) > time.time()
        if change == "legacy":
            assert jobs.current(c, SITE, job)["errorCode"] == "GENERATION_TIMEOUT"
        if change in ("missing", "changed", "completed"):
            put(c, SITE, "job-run", job, "new")
            put(c, SITE, "job-lease", job, time.time() + 60)
            if change == "completed":
                # Pre-upgrade records have the reply but no intent ordinal.
                put(c, SITE, "job-meta", job, {"type": "generate"})
    if change in ("missing", "changed"):
        with running(SITE, job, "new"), pytest.raises(RuntimeError, match="model result unknown"):
            ask()
        with db() as c:
            assert get(c, SITE, "job-meta", job)["recovery"] == "MODEL_RESULT_UNKNOWN"
    if change == "completed":
        with running(SITE, job, "new"):
            assert ask() == b"old"
    assert len(calls) == 1


def test_changed_settings_do_not_silently_change_recovered_job(monkeypatch):
    queue = pending(monkeypatch)
    stored()
    monkeypatch.setenv("GRIGO_SECTIONS", "1")
    jobs.recover_jobs()
    assert queue == []
    with db() as c:
        assert get(c, SITE, "job", "recover")["status"] == "failed"
        assert get(c, SITE, "job-meta", "recover")["recovery"] == "SETTINGS_CHANGED"


def test_sections_recovery_keeps_random_plan_and_reuses_reply(monkeypatch):
    monkeypatch.setenv("GRIGO_SECTIONS", "1")
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    job = stored("b" * 32)
    with db() as c:
        put(c, SITE, "job-lease", job, time.time() + 60)
    plans, calls = [], []

    def call(*args):
        calls.append(args)
        return json.dumps(A["spec"]).encode()

    def sections(prompt, stopped, rng=random, files=()):
        # Like compose.draw(), the selected plan appears in both model inputs.
        plan = str(rng.getrandbits(128))
        plans.append(plan)
        result = provider.ask("rules:" + plan, prompt + plan, json.loads, stopped,
                              "sections", files=files)
        if len(plans) == 1:
            raise SystemExit("process died after storing section reply")
        return {"spec": result, "reason": None}

    monkeypatch.setitem(sys.modules, "workers.ai.sections.generate", SimpleNamespace(generate=sections))
    monkeypatch.setattr(provider, "openai", lambda tokens: call)
    with pytest.raises(SystemExit):
        jobs.run_owned("old", SITE, job, A["prompt"], None, 0, None, (), True)
    queue = pending(monkeypatch)
    jobs.recover_jobs()
    execute(queue[0])
    assert len(plans) == 2 and plans[0] == plans[1]
    assert len(calls) == 1
    with db() as c:
        assert get(c, SITE, "job", job)["status"] == "succeeded"


def test_recovery_reads_attachment_data_only_for_claimable_jobs(monkeypatch):
    queue = pending(monkeypatch)
    stored("live", files=[("large.webp", b"x" * 1_000_000)])
    stored("waiting", files=[("large.webp", b"y" * 1_000_000)])
    with db() as c:
        put(c, SITE, "job-lease", "live", time.time() + 60)
    reads = []
    original = jobs.db

    class TracedConnection:
        def __init__(self, connection):
            self.connection = connection

        def execute(self, sql, params=()):
            if sql.startswith("SELECT") and ("job-input" in sql or "job-input" in params):
                reads.append((sql, params))
            return self.connection.execute(sql, params)

    from contextlib import contextmanager

    @contextmanager
    def traced():
        with original() as c:
            yield TracedConnection(c)

    monkeypatch.setattr(jobs, "db", traced)
    jobs.recover_jobs()
    assert len(queue) == 1
    assert reads == [
        ("SELECT site,id FROM records WHERE kind='job-input' ORDER BY site,id", ()),
        ("SELECT data FROM records WHERE site=? AND kind=? AND id=?", (SITE, "job-input", "waiting")),
    ]


def test_status_checks_input_existence_without_loading_attachments(monkeypatch):
    job = stored(files=[("large.webp", b"x" * 1_000_000)])
    original = jobs.get

    def get_without_input(c, site, kind, key):
        assert kind != "job-input", "status must not deserialize attachments"
        return original(c, site, kind, key)

    monkeypatch.setattr(jobs, "get", get_without_input)
    with db() as c:
        assert jobs.current(c, SITE, job)["status"] == "running"


def test_checkpoint_write_failure_keeps_paid_response(monkeypatch):
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    job = stored("c" * 32)
    with db() as c:
        put(c, SITE, "job-lease", job, time.time() + 60)
    calls = []

    def call(*args):
        calls.append(args)
        return json.dumps(A["spec"]).encode()

    def generate(prompt, stopped, files):
        return provider.ask("rules", prompt, json.loads, stopped, "generate", files=files)

    original = put

    def failed_checkpoint(c, site, kind, key, data):
        if kind == "job-call" and "reply" in data:
            raise sqlite3.OperationalError("database is locked")
        original(c, site, kind, key, data)

    monkeypatch.setattr("packages.local.put", failed_checkpoint)
    monkeypatch.setattr(provider, "openai", lambda tokens: call)
    monkeypatch.setattr(provider, "generate", generate)
    jobs.run_owned("old", SITE, job, A["prompt"], None, 0, None, (), True)
    assert len(calls) == 1
    with db() as c:
        assert get(c, SITE, "job", job)["status"] == "succeeded"
        assert get(c, SITE, "job-run", job) is None


def test_poisoned_recovery_does_not_block_another_site(monkeypatch):
    queue = pending(monkeypatch)
    stored("a-broken")
    with db() as c:
        snapshot = get(c, SITE, "job-input", "a-broken")
        snapshot.pop("prompt")
        put(c, SITE, "job-input", "a-broken", snapshot)
    stored("z-good")
    jobs.recover_jobs()
    assert len(queue) == 1 and queue[0][0][3] == "z-good"
    with db() as c:
        assert get(c, SITE, "job", "a-broken")["status"] == "failed"
        assert get(c, SITE, "job-meta", "a-broken")["recovery"] == "INVALID_RECOVERY_INPUT"
        assert get(c, SITE, "job-run", "a-broken") is None
    execute(queue[0])


def test_repeated_worker_crashes_exhaust_recovery_budget(monkeypatch):
    queue = pending(monkeypatch)
    job = stored()
    for attempt in range(jobs.RECOVERIES):
        jobs.recover_jobs()
        assert len(queue) == attempt + 1
        jobs.WORKING.clear()
        with db() as c:
            put(c, SITE, "job-lease", job, time.time() - 1)
    jobs.recover_jobs()
    assert len(queue) == jobs.RECOVERIES
    with db() as c:
        assert get(c, SITE, "job", job)["status"] == "failed"
        assert get(c, SITE, "job-meta", job)["recovery"] == "RECOVERY_LIMIT"
        assert get(c, SITE, "job-input", job) is None
        assert get(c, SITE, "job-run", job) is None


def test_provider_import_does_not_load_local_env():
    result = subprocess.run([sys.executable, "-c", """
import sys
from workers.ai import provider
assert 'packages.local' not in sys.modules
"""], capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode == 0, result.stderr


def test_kind_queries_use_an_index():
    with db() as c:
        plan = c.execute("EXPLAIN QUERY PLAN SELECT site,id FROM records WHERE kind='job-input'").fetchall()
    assert any("records_kind" in row[-1] for row in plan)


def test_lifespan_recovers_job_after_process_exit(monkeypatch):
    root = Path.cwd()
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, (
        root, root / "apps/control-api", root / "apps/runtime-api"))), "GRIGO_AI_MODE": "mock"}
    code = """
import os, time
from concurrent.futures import Future
from types import SimpleNamespace
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
import jobs
from main import app
from packages.local import db, put
jobs.POOL = SimpleNamespace(submit=lambda *args: Future())
BackgroundTasks.add_task = lambda *args: None
client = TestClient(app, headers={'Authorization': 'Bearer dev-a'})
reply = client.post('/v1/sites/founder-a/generations', json={'prompt':'작업 복구 시험', 'asked':True}, headers={'Idempotency-Key':'crash'})
assert reply.status_code == 202
job = reply.json()['jobId']
with db() as c:
    put(c, 'founder-a', 'job-lease', job, time.time() - 1)
print(job, flush=True)
os._exit(0)
"""
    child = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                           text=True, timeout=15, check=False)
    assert child.returncode == 0, child.stderr
    job = child.stdout.strip()
    with TestClient(app, headers={"Authorization": "Bearer dev-a"}) as client:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            result = client.get(f"{PATH}/{job}").json()
            if result["status"] != "running":
                break
            time.sleep(0.05)
        assert result["status"] == "succeeded"
        assert result["jobId"] == job
    with db() as c:
        assert get(c, SITE, "draft", "current")["version"] == 1
