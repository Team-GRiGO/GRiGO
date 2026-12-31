import json
import signal
import subprocess

import pytest

from scripts import codebuild_e2e as e2e


def test_report_must_pass_every_case():
    report = {
        "status": "SUCCEEDED",
        "testSummary": {"total": 2, "statusCounts": {"SUCCEEDED": 2}},
    }
    assert e2e.report_total(report) == 2
    report["testSummary"]["statusCounts"] = {"SUCCEEDED": 1, "SKIPPED": 1}
    with pytest.raises(RuntimeError):
        e2e.report_total(report)


@pytest.mark.parametrize("status", ["SUCCEEDED", "FAILED", "STOPPED", "CANCELLED"])
def test_build_results_and_cancellation(monkeypatch, tmp_path, status):
    monkeypatch.setenv("E2E_PROJECT", "e2e")
    monkeypatch.setenv("GITHUB_SHA", "test-sha")
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setenv("AWS_REGION", "ap-northeast-2")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    builds = []
    stopped = []
    reads = {"batch-get-builds": 0, "batch-get-reports": 0}
    monkeypatch.setattr(e2e, "cancelled", False)
    monkeypatch.setattr(e2e.time, "sleep", lambda _: None)

    def aws(command, *args):
        if command == "start-build":
            build = {
                "id": f"build-{len(builds)}",
                "buildComplete": True,
                "buildStatus": status,
                "environment": {"environmentVariables": json.loads(args[-1])},
            }
            build["arn"] = f"arn:build/{build['id']}"
            build["reportArns"] = [build["id"]]
            builds.append(build)
            return {"build": build}
        if command == "batch-get-builds":
            if status == "CANCELLED":
                signal.raise_signal(signal.SIGINT)
                return {"builds": []}
            reads[command] += 1
            if reads[command] == 1:
                raise subprocess.CalledProcessError(1, command)
            return {"builds": builds}
        if command == "batch-get-reports":
            reads[command] += 1
            if reads[command] == 1:
                raise subprocess.TimeoutExpired(command, 4)
            return {
                "reports": [
                    {
                        "executionId": f"arn:build/{args[-1]}",
                        "status": "SUCCEEDED",
                        "testSummary": {"total": 2, "statusCounts": {"SUCCEEDED": 2}},
                    }
                ]
            }
        if command == "stop-build":
            stopped.append(args[-1])
            return {}
        raise AssertionError(command)

    monkeypatch.setattr(e2e, "aws", aws)
    if status == "SUCCEEDED":
        e2e.main()
        assert "Total passed: **2**" in (tmp_path / "summary").read_text(
            encoding="utf-8"
        )
        assert not stopped
        assert reads == {"batch-get-builds": 2, "batch-get-reports": 2}
    elif status == "CANCELLED":
        previous = signal.signal(signal.SIGINT, e2e.cancel)
        try:
            with pytest.raises(InterruptedError):
                e2e.main()
        finally:
            signal.signal(signal.SIGINT, previous)
        assert stopped == ["build-0"]
        assert "Total passed:" not in (tmp_path / "summary").read_text(encoding="utf-8")
    else:
        with pytest.raises(RuntimeError):
            e2e.main()
        assert not stopped
        assert "Total passed:" not in (tmp_path / "summary").read_text(encoding="utf-8")
    assert len(builds) == 1


def test_read_retries_are_bounded(monkeypatch):
    calls = []

    def fail(*args):
        calls.append(args)
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(e2e, "aws", fail)
    monkeypatch.setattr(e2e.time, "sleep", lambda _: None)
    with pytest.raises(subprocess.CalledProcessError):
        e2e.read_aws("batch-get-builds", deadline=e2e.time.monotonic() + 10)
    assert len(calls) == e2e.READ_ATTEMPTS
