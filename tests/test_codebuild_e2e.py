import json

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


@pytest.mark.parametrize("status", ["SUCCEEDED", "FAILED", "STOPPED"])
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
            return {"builds": builds}
        if command == "batch-get-reports":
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
        assert (tmp_path / "output").read_text().strip() == "total=6"
        assert not stopped
    else:
        with pytest.raises(RuntimeError):
            e2e.main()
        assert set(stopped) == {"build-1", "build-2"}
        assert not (tmp_path / "output").exists()
    assert len(builds) == 3
