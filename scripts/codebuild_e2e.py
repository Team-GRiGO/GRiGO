"""Start three independent AWS browser builds and require every report to pass."""

import concurrent.futures
import hashlib
import json
import os
import signal
import subprocess
import time

SHARDS = 3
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
        raise RuntimeError("Set AWS_E2E_PROJECT in the GitHub e2e environment")
    sha = os.environ["GITHUB_SHA"]
    run = os.environ["GITHUB_RUN_ID"] + "-" + os.environ["GITHUB_RUN_ATTEMPT"]
    ids = {}
    finished = set()
    started = time.monotonic()
    deadline = started + 20 * 60
    summary(f"### AWS E2E · `{sha}` · run `{run}`")
    try:
        for shard in range(1, SHARDS + 1):
            if cancelled:
                raise InterruptedError("CI cancelled")
            values = {
                "GRIGO_E2E_SHA": sha,
                "GRIGO_E2E_RUN": run,
                "GRIGO_E2E_SHARD": f"{shard}/{SHARDS}",
            }
            overrides = [
                {"name": key, "value": value, "type": "PLAINTEXT"}
                for key, value in values.items()
            ]
            token = hashlib.sha256(f"{project}:{run}:{shard}".encode()).hexdigest()
            args = (
                "start-build",
                "--project-name",
                project,
                "--idempotency-token",
                token,
                "--environment-variables-override",
                json.dumps(overrides),
            )
            try:
                build = aws(*args)["build"]
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                # Resolve an ambiguous start with the same token, including during cancellation.
                build = aws(*args)["build"]
            ids[build["id"]] = values
            region = os.environ["AWS_REGION"]
            summary(
                f"- Shard {shard}: [{build['id']}](https://{region}.console.aws.amazon.com/codesuite/codebuild/projects/{project}/build/{build['id']}/?region={region})"
            )

        total = 0
        while len(finished) < SHARDS:
            builds = read_aws("batch-get-builds", "--ids", *ids, deadline=deadline)[
                "builds"
            ]
            for build in builds:
                build_id = build["id"]
                if build_id in finished or not build["buildComplete"]:
                    continue
                finished.add(build_id)
                actual = {
                    item["name"]: item["value"]
                    for item in build["environment"]["environmentVariables"]
                }
                expected = ids[build_id]
                shard = expected["GRIGO_E2E_SHARD"]
                status = build["buildStatus"]
                summary(f"- Shard {shard}: **{status}**")
                if status != "SUCCEEDED" or any(
                    actual.get(key) != value for key, value in expected.items()
                ):
                    raise RuntimeError(
                        f"Shard {shard} failed or has incorrect execution metadata. Rerun the CI job after inspecting the build."
                    )
                reports = read_aws(
                    "batch-get-reports",
                    "--report-arns",
                    *build["reportArns"],
                    deadline=deadline,
                )["reports"]
                if len(reports) != 1 or reports[0]["executionId"] != build["arn"]:
                    raise RuntimeError(f"Shard {shard} has no matching browser report")
                count = report_total(reports[0])
                total += count
                summary(f"  - {count} tests passed")
            if len(finished) < SHARDS:
                time.sleep(3)
        if cancelled:
            raise InterruptedError("CI cancelled")
        summary(
            f"Total passed: **{total}** · AWS execution: {time.monotonic() - started:.0f}s. The checks job compares this with the complete test list."
        )
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"total={total}\n")
    finally:
        with concurrent.futures.ThreadPoolExecutor(max_workers=SHARDS) as executor:
            list(executor.map(stop, set(ids) - finished))


if __name__ == "__main__":
    signal.signal(signal.SIGINT, cancel)
    signal.signal(signal.SIGTERM, cancel)
    main()
