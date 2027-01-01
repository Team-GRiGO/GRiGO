import json
import runpy
import shutil
import signal
import subprocess
from pathlib import Path
from textwrap import dedent

import pytest

from scripts import codebuild_e2e as e2e

SPEC = Path(__file__).resolve().parents[1] / "infra/terraform/e2e/buildspec.yml"
TARGET = "https://dexampleonly1.cloudfront.net"
PARAMETER = "/grigo/e2e/viewer/dexampleonly1"


def spec_script(tmp_path, phase, origin, signed, approved="a" * 40):
    command = SPEC.read_text(encoding="utf8").split(f"\n  {phase}:\n", 1)[1]
    script = command.split("<<'PY'\n", 1)[1].split("\n        PY", 1)[0]
    target = tmp_path / (phase + ".py")
    rendered = dedent(script).replace("${signed}", str(signed).lower()).replace("${target_origin}", origin)
    rendered = rendered.replace("${release_sha}", approved if signed else "")
    target.write_text(rendered.replace("${viewer_parameter}", PARAMETER if signed else ""), encoding="utf8")
    return str(target)


@pytest.mark.parametrize(("revision", "approved", "checkout", "failure"), [
    ("a" * 40, "a" * 40, "a" * 40, None),
    ("b" * 40, "b" * 40, "b" * 40, None),
    ("c" * 40, "c" * 40, "", "not a current"),
    ("a" * 40 + "\n", "a" * 40, "", "Invalid smoke"),
    ("a" * 40, "a" * 40, "b" * 40, "Checkout does not match"),
    ("b" * 40, "a" * 40, "b" * 40, "reviewed release"),
    ("a" * 40, "", "a" * 40, "reviewed release"),
    ("a" * 40, "a" * 40, "a" * 40, "Viewer overrides"),
])
def test_install_only_sees_a_branch_tip_and_no_viewer(tmp_path, monkeypatch, revision, approved, checkout, failure):
    """Exercise the embedded installation code with fake git, npm and Chrome."""
    monkeypatch.setenv("GRIGO_E2E_SHA", revision)
    monkeypatch.setenv("GRIGO_E2E_RUN", "23-1")
    monkeypatch.setenv("GRIGO_E2E_TARGET_ORIGIN", TARGET)
    monkeypatch.delenv("GRIGO_E2E_VIEWER", raising=False)
    if failure == "Viewer overrides":
        monkeypatch.setenv("GRIGO_E2E_VIEWER", "example-viewer")
    monkeypatch.setenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "example-credential")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(shutil, "which", lambda _: None)
    calls = []

    def child(args, *, env, **kwargs):
        assert set(env) == {"PATH", "HOME", "CI", "GIT_TERMINAL_PROMPT"}
        assert "example-viewer" not in str(args) and "example-credential" not in str(args)
        calls.append(tuple(args))
        if args[1] == "rev-parse":
            return {
                "refs/remotes/e2e/main^{commit}": "a" * 40,
                "refs/remotes/e2e/develop^{commit}": "b" * 40,
                "HEAD^{commit}": checkout,
            }[args[-1]].encode()
        assert kwargs["check"]

    monkeypatch.setattr(subprocess, "run", child)
    monkeypatch.setattr(subprocess, "check_output", child)
    script = spec_script(tmp_path, "pre_build", TARGET, True, approved)
    if failure:
        with pytest.raises(SystemExit, match=failure):
            runpy.run_path(script)
        if failure in {"reviewed release", "Viewer overrides"}:
            assert not calls
        assert not any(c[0] in ("npm", "node", "google-chrome") for c in calls)
    else:
        runpy.run_path(script)
        assert calls[1] == (
            "git", "fetch", "--no-tags", "--no-recurse-submodules", "--depth=1",
            "https://github.com/Team-GRiGO/GRiGO.git",
            "refs/heads/main:refs/remotes/e2e/main", "refs/heads/develop:refs/remotes/e2e/develop",
        )
        assert ("npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund") in calls
        assert any(cmd[:3] == ("git", "ls-files", "--error-unmatch") for cmd in calls)
        assert calls[-2][:3] == ("node", "node_modules/@playwright/test/cli.js", "install")


@pytest.mark.parametrize("case", [
    "signed", "legacy", "override", "legacy-override", "wrong-revision", "moved-tip",
    "changed-head", "dirty", "missing", "wrong-type", "wrong-path", "new-version",
    "empty", "malformed", "unavailable", "operator", "missing-runner",
])
def test_only_the_verified_cloudfront_runner_inherits_the_viewer(monkeypatch, tmp_path, capsys, case):
    signed = not case.startswith("legacy")
    valid = case in {"signed", "legacy"}
    origin = TARGET if signed else "https://isolated.example"
    monkeypatch.chdir(tmp_path)
    for name, value in {
        "GRIGO_E2E_SHA": ("b" if case == "wrong-revision" else "a") * 40,
        "GRIGO_E2E_RUN": "123-1", "GRIGO_E2E_TARGET_ORIGIN": origin,
        "CODEBUILD_BUILD_ID": "sample:build", "HOME": str(tmp_path), "AWS_SESSION_TOKEN": "example-token",
    }.items():
        monkeypatch.setenv(name, value)
    if case.endswith("override"):
        monkeypatch.setenv("GRIGO_E2E_VIEWER", "example-viewer")
    else:
        monkeypatch.delenv("GRIGO_E2E_VIEWER", raising=False)
    monkeypatch.setenv("GRIGO_E2E_FADMIN", "1" if case == "operator" else "0")
    viewer_module = tmp_path / "infra/terraform/e2e/viewer.ts"
    viewer_module.parent.mkdir(parents=True)
    if case != "missing-runner":
        viewer_module.touch()
    runner = spec_script(tmp_path, "build", origin, signed)
    calls, stages = [], []

    def child(args, *, env, **kwargs):
        if args[0] == "git":
            assert "AWS_SESSION_TOKEN" not in env and "GRIGO_E2E_VIEWER" not in env
            stages.append(args[1])
            if args[1] == "rev-parse":
                return (b"b" if case == "changed-head" else b"a") * 40
            if args[1] == "diff":
                if case == "dirty":
                    raise subprocess.CalledProcessError(1, args)
                return None
            assert args[1] == "ls-remote"
            return (b"b" if case == "moved-tip" else b"a") * 40 + b"\trefs/heads/develop\n"
        if args[0] == "aws":
            assert signed and stages == ["rev-parse", "diff", "ls-remote"]
            assert args[:3] == ["aws", "ssm", "get-parameters"]
            assert args[args.index("--names") + 1] == PARAMETER and "--with-decryption" in args
            assert "GRIGO_E2E_VIEWER" not in env and "example-viewer" not in str(args)
            assert kwargs["stdout"] == subprocess.PIPE and kwargs["stderr"] == subprocess.DEVNULL
            stages.append("ssm")
            if case == "unavailable":
                raise subprocess.TimeoutExpired(args, 20, output="example-viewer")
            if case == "malformed":
                return subprocess.CompletedProcess(args, 0, b"example-viewer")
            row = {
                "Name": PARAMETER if case != "wrong-path" else "/different",
                "Value": "example-viewer" if case != "empty" else "",
                "Type": "SecureString" if case != "wrong-type" else "String",
                "Version": 2 if case == "new-version" else 1,
            }
            response = {"Parameters": [] if case == "missing" else [row], "InvalidParameters": []}
            return subprocess.CompletedProcess(args, 0, json.dumps(response).encode())
        assert "AWS_SESSION_TOKEN" not in env and "example-viewer" not in str(args)
        browser = args[1] == "node_modules/@playwright/test/cli.js"
        assert ("GRIGO_E2E_VIEWER" in env) == (signed and browser)
        if signed and browser:
            assert env["GRIGO_E2E_VIEWER"] == "example-viewer"
            assert kwargs["stderr"] == subprocess.DEVNULL
        calls.append(browser)
        return b"2\n"

    monkeypatch.setattr(subprocess, "run", child)
    monkeypatch.setattr(subprocess, "check_output", child)
    if valid:
        runpy.run_path(runner)
        assert calls == [True, False, True, False]
        assert stages == (["rev-parse", "diff", "ls-remote", "ssm"] if signed else [])
    else:
        with pytest.raises((SystemExit, subprocess.CalledProcessError)) as failure:
            runpy.run_path(runner)
        assert not calls and "example-viewer" not in str(failure.value)
        if case in {"wrong-revision", "moved-tip", "changed-head", "dirty", "operator", "missing-runner",
                    "legacy-override", "override"}:
            assert "ssm" not in stages
    captured = capsys.readouterr()
    assert "example-viewer" not in captured.out + captured.err and "example-token" not in captured.out + captured.err
    if valid:
        assert captured.out.strip() == "2"


def test_environment_pin_is_checked_before_checkout_or_oidc():
    workflow = (SPEC.parents[3] / ".github/workflows/aws-e2e.yml").read_text(encoding="utf8")
    guard = workflow.index('"$E2E_RELEASE_SHA" != "$GITHUB_SHA"')
    assert workflow.index("vars.AWS_E2E_RELEASE_SHA") < guard
    assert guard < workflow.index("actions/checkout@") < workflow.index("aws-actions/configure-aws-credentials@")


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
