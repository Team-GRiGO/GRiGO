import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import jobs
import pytest
from admin import tasks
from packages.local import db, get, put


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))


def store(job="slow", status="running", until=None):
    with db() as c:
        put(c, "founder-a", "job", job, dict(
            jobId=job, status=status, startedAt=time.time() - 200,
        ))
        put(c, "founder-a", "job-lease", job,
            until if until is not None else time.time() + jobs.LEASE_SECONDS)


def test_renewed_lease_survives_read_from_another_process(monkeypatch):
    store()
    started, release = Event(), Event()
    monkeypatch.setattr(jobs, "LEASE_SECONDS", 3)

    def finish(*args):
        started.set()
        assert release.wait(15)

    monkeypatch.setattr(jobs, "finish", finish)
    root = Path.cwd()
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, (
        root, root / "apps/control-api", root / "apps/runtime-api",
    )))}
    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(jobs.run_job, "founder-a", "slow")
        try:
            assert started.wait(5)
            with db() as c:
                # A short initial lease makes renewal observable without a long test.
                initial = time.time() + 3
                put(c, "founder-a", "job-lease", "slow", initial)
            time.sleep(1.3)
            result = subprocess.run([
                sys.executable, "-c",
                "from jobs import current; from packages.local import db; "
                "cxt=db(); c=cxt.__enter__(); "
                "assert current(c,'founder-a','slow')['status']=='running'; "
                "cxt.__exit__(None,None,None)",
            ], env=env, capture_output=True, text=True, timeout=10)
            assert result.returncode == 0, result.stderr
            with db() as c:
                assert get(c, "founder-a", "job-lease", "slow") > max(initial, time.time())
        finally:
            release.set()
            worker.result(5)
    with db() as c:
        assert get(c, "founder-a", "job-lease", "slow") is None


@pytest.mark.parametrize("live", [True, False])
def test_operator_and_owner_share_lease_expiration(live):
    store(until=time.time() + (30 if live else -1))
    with db() as c:
        [task] = list(tasks(c))
        assert task.outcome == ("running" if live else "GENERATION_TIMEOUT")
        assert get(c, "founder-a", "job", "slow")["status"] == "running"
        result = jobs.current(c, "founder-a", "slow")
        assert result["status"] == ("running" if live else "failed")
        assert (get(c, "founder-a", "job-lease", "slow") is not None) == live


def test_expired_lease_cannot_be_renewed_or_start_model(monkeypatch):
    store(until=time.time() - 1)
    calls = []
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setattr("workers.ai.provider.generate", lambda *a, **k: calls.append(a))
    with db() as c:
        assert not jobs.renew_lease(c, "founder-a", "slow")
    jobs.finish("founder-a", "slow", "page", None, 0)
    assert calls == []


def test_cancelled_worker_holds_owner_slots_across_sites_until_release():
    for site in ("founder-a", "founder-b"):
        with db() as c:
            put(c, site, "job", "cancelled", dict(jobId="cancelled", status="failed", errorCode="CANCELLED"))
            put(c, site, "job-lease", "cancelled", time.time() + 30)
            put(c, site, "running-jobs", "current", ["cancelled"])
    with db() as c:
        with pytest.raises(jobs.HTTPException) as error:
            jobs.claim(c, "founder-a", "retry", ["founder-a", "founder-b"])
        assert error.value.status_code == 429
        assert error.value.detail == "CANCELLED_JOBS_DRAINING"
        jobs.release_lease(c, "founder-b", "cancelled")
        jobs.claim(c, "founder-a", "retry", ["founder-a", "founder-b"])


def test_shutdown_and_deploy_budgets_cover_provider_deadline():
    from workers.ai.provider import TIMEOUT

    root = Path.cwd()
    unit = (root / "infra/ec2/grigo-web@.service").read_text()
    stop = int(unit.split("TimeoutStopSec=")[1].splitlines()[0])
    workflow = (root / ".github/workflows/ci.yml").read_text()
    deploy = (root / "infra/ec2/deploy.sh").read_text()
    assert TIMEOUT + 120 <= stop
    assert f"TimeoutStopSec={stop}" in deploy
    # SSM includes the build, health checks and draining; Actions also polls SSM.
    ssm = int(re.search(r'executionTimeout":\["(\d+)"\]', workflow.replace("\\", "")).group(1))
    actions = int(re.search(r"timeout-minutes: (\d+)", workflow.split("  deploy:")[1]).group(1)) * 60
    assert stop + 600 < ssm < actions
