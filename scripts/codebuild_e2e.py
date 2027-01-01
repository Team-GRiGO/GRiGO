"""Run the approved AWS-only browser smoke and verify its build report."""

import hashlib
import json
import os
import signal
import subprocess
import time

READ_ATTEMPTS = 3
cancelled = False


def cancel(_signal, _frame):
    global cancelled
    cancelled = True


def aws(*args):
    result = subprocess.run(
        [
            "aws",
            "codebuild",
            *args,
            "--output",
            "json",
            "--no-cli-pager",
            "--cli-connect-timeout",
            "3",
            "--cli-read-timeout",
            "3",
        ],
        check=False,
        capture_output=True,
        text=True,
        start_new_session=True,
        timeout=4,
        env={**os.environ, "AWS_MAX_ATTEMPTS": "1"},
    )
    if result.returncode:
        print(result.stderr.strip(), flush=True)
        result.check_returncode()
    return json.loads(result.stdout)


def stop(build_id):
    try:
        aws("stop-build", "--id", build_id)
        print(f"Requested cancellation of {build_id}", flush=True)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError):
        print(
            f"Could not stop {build_id}; check AWS (build has a bounded timeout).",
            flush=True,
        )


def require_active(deadline):
    if cancelled or time.monotonic() >= deadline:
        raise InterruptedError("CI cancelled or timed out")


def read_aws(*args, deadline):
    for attempt in range(READ_ATTEMPTS):
        require_active(deadline)
        try:
            return aws(*args)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == READ_ATTEMPTS - 1:
                raise
            print(
                f"{args[0]} failed; retrying ({attempt + 1}/{READ_ATTEMPTS})",
                flush=True,
            )
            require_active(deadline)
            time.sleep(1)


def summary(line):
    print(line, flush=True)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as output:
        output.write(line + "\n")


def report_total(report):
    tests = report["testSummary"]
    total = tests["total"]
    if (
        report["status"] != "SUCCEEDED"
        or total <= 0
        or tests["statusCounts"].get("SUCCEEDED", 0) != total
    ):
        raise RuntimeError("Browser report contains failed, skipped or missing tests")
    return total


def main():
    project = os.environ["E2E_PROJECT"]
    if not project:
        raise RuntimeError("Set AWS_E2E_PROJECT in the GitHub e2e-aws environment")
    sha = os.environ["GITHUB_SHA"]
    run = os.environ["GITHUB_RUN_ID"] + "-" + os.environ["GITHUB_RUN_ATTEMPT"]
    values = {"GRIGO_E2E_SHA": sha, "GRIGO_E2E_RUN": run}
    overrides = [
        {"name": key, "value": value, "type": "PLAINTEXT"}
        for key, value in values.items()
    ]
    token = hashlib.sha256(f"{project}:{run}".encode()).hexdigest()
    args = (
        "start-build",
        "--project-name",
        project,
        "--idempotency-token",
        token,
        "--environment-variables-override",
        json.dumps(overrides),
    )
    build_id = None
    finished = False
    started = time.monotonic()
    deadline = started + 16 * 60
    summary(f"### AWS smoke · `{sha}` · run `{run}`")
    try:
        require_active(deadline)
        try:
            build = aws(*args)["build"]
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            # Resolve an ambiguous start using the same token, including on cancellation.
            build = aws(*args)["build"]
        build_id = build["id"]
        region = os.environ["AWS_REGION"]
        summary(
            f"- [CodeBuild {build_id}](https://{region}.console.aws.amazon.com/codesuite/codebuild/projects/{project}/build/{build_id}/?region={region})"
        )
        while not finished:
            result = read_aws("batch-get-builds", "--ids", build_id, deadline=deadline)
            builds = result["builds"]
            if not builds:
                time.sleep(3)
                continue
            build = builds[0]
            if build["id"] != build_id:
                raise RuntimeError("Unexpected CodeBuild execution ID")
            finished = build["buildComplete"]
            if not finished:
                time.sleep(3)
        require_active(deadline)
        actual = {
            item["name"]: item["value"]
            for item in build["environment"]["environmentVariables"]
        }
        status = build["buildStatus"]
        summary(f"- AWS smoke: **{status}**")
        if status != "SUCCEEDED" or any(
            actual.get(key) != value for key, value in values.items()
        ):
            raise RuntimeError(
                "AWS smoke failed or execution metadata differs. Check the CodeBuild log and rerun after resolving the cause."
            )
        reports = read_aws(
            "batch-get-reports",
            "--report-arns",
            *build["reportArns"],
            deadline=deadline,
        )["reports"]
        if len(reports) != 1 or reports[0]["executionId"] != build["arn"]:
            raise RuntimeError("No matching AWS smoke report")
        count = report_total(reports[0])
        require_active(deadline)
        summary(
            f"Total passed: **{count}** · AWS execution: {time.monotonic() - started:.0f}s"
        )
    finally:
        if build_id and not finished:
            stop(build_id)


if __name__ == "__main__":
    signal.signal(signal.SIGINT, cancel)
    signal.signal(signal.SIGTERM, cancel)
    main()
