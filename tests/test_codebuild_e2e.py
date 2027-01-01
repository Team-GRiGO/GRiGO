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


@pytest.mark.parametrize("sha", ["main", "a" * 7, "x" * 40, "a" * 40 + "\n"])
def test_no_build_request_for_an_invalid_revision(monkeypatch, sha):
    monkeypatch.setenv("E2E_PROJECT", "e2e")
    monkeypatch.setenv("GITHUB_SHA", sha)
    monkeypatch.setattr(e2e, "aws", lambda *args: pytest.fail("CodeBuild should not run"))
    with pytest.raises(RuntimeError, match="exact GitHub commit"):
        e2e.main()


@pytest.mark.parametrize("code", ["AccessDenied", "ResourceNotFoundException", "Throttling", "PrivateToken"])
def test_cli_emits_known_error_code_only(monkeypatch, capsys, code):
    failure = f"An error occurred ({code}) when calling the StartBuild operation: private IAM details"
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, 254, "", failure))
    with pytest.raises(subprocess.CalledProcessError):
        e2e.aws("start-build")
    log = capsys.readouterr().out
    assert "exit 254" in log and "private IAM" not in log
    assert (code in log) == (code != "PrivateToken")


@pytest.mark.parametrize("status", [
    "SUCCEEDED", "FAILED", "STOPPED", "CANCELLED", "wrong-project", "wrong-arn",
    "wrong-sha", "wrong-run", "duplicate-sha", "missing-count", "extra-report",
    "report-arn", "report-execution", "truncated", "partial", "cancel-on-report",
    "start-project", "start-arn", "foreign-id",
])
def test_build_results_and_cancellation(monkeypatch, tmp_path, status):
    monkeypatch.setenv("E2E_PROJECT", "e2e")
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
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
                "id": "other:build-0" if status == "foreign-id" else f"e2e:build-{len(builds)}",
                "projectName": "other" if status == "start-project" else "e2e",
                "buildComplete": True,
                "buildStatus": status if status in {"FAILED", "STOPPED"} else "SUCCEEDED",
                "environment": {"environmentVariables": json.loads(args[-1])},
                "exportedEnvironmentVariables": [{"name": "GRIGO_E2E_TOTAL", "value": "2"}],
            }
            if status != "start-arn":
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
            build = builds[0]
            variables = build["environment"]["environmentVariables"]
            if status == "wrong-project":
                build["projectName"] = "another"
            elif status == "wrong-arn":
                build["arn"] = "arn:build/unrelated"
            elif status == "wrong-sha":
                variables[0]["value"] = "b" * 40
            elif status == "wrong-run":
                variables[1]["value"] = "123-2"
            elif status == "duplicate-sha":
                variables.insert(0, {"name": "GRIGO_E2E_SHA", "value": "b" * 40})
            elif status == "missing-count":
                build.pop("exportedEnvironmentVariables")
            elif status == "extra-report":
                build["reportArns"].append("unexpected")
            return {"builds": builds}
        if command == "batch-get-reports":
            reads[command] += 1
            if reads[command] == 1:
                raise subprocess.TimeoutExpired(command, 4)
            if status == "cancel-on-report":
                e2e.cancel(None, None)
            total = 1 if status == "partial" else 2
            return {
                "reports": [
                    {
                        "arn": "other" if status == "report-arn" else args[-1],
                        "executionId": "other" if status == "report-execution" else f"arn:build/{args[-1]}",
                        "status": "SUCCEEDED",
                        "truncated": status == "truncated",
                        "testSummary": {"total": total, "statusCounts": {"SUCCEEDED": total}},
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
    elif status in {"CANCELLED", "cancel-on-report"}:
        previous = signal.signal(signal.SIGINT, e2e.cancel)
        try:
            with pytest.raises(InterruptedError):
                e2e.main()
        finally:
            signal.signal(signal.SIGINT, previous)
        assert stopped == (["e2e:build-0"] if status == "CANCELLED" else [])
    else:
        with pytest.raises(RuntimeError):
            e2e.main()
        cancel = status in {"wrong-project", "wrong-arn", "start-project", "start-arn"}
        assert stopped == (["e2e:build-0"] if cancel else [])
    if status != "SUCCEEDED":
        summary = (tmp_path / "summary").read_text(encoding="utf-8")
        assert "Total passed:" not in summary and "SUCCEEDED" not in summary
        assert "before retrying" in summary
        assert ("[CodeBuild e2e:build-0]" in summary) == (status != "foreign-id")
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
