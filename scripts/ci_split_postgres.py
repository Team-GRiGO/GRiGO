"""Attach a fresh PostgreSQL 17 cluster to the existing CI test run."""

import os
import re
import secrets
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

# The dump/restore test also calls 'docker compose exec -T db'. Force both
# callers onto this project, with no mounts from the checkout or existing DB.
COMPOSE = """\
services:
  db:
    image: postgres:17-alpine
    environment:
      POSTGRES_DB: grigo
      POSTGRES_USER: grigo
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?missing temporary password}
    ports: ["127.0.0.1::5432"]
    tmpfs: ["/var/lib/postgresql/data"]
    healthcheck:
      test: ["CMD", "pg_isready", "-h", "127.0.0.1", "-U", "grigo", "-d", "grigo"]
      interval: 2s
      timeout: 3s
      retries: 20
"""


def require_postgres_results(report: Path) -> None:
    # A missing DSN or pre-existing roles can skip entire suites with exit code 0.
    suites = {path.stem for path in Path("tests").glob("test_split_*.py")}
    if not suites:
        raise SystemExit("Missing split database suites")
    suites.update(("test_postgres_boundaries", "test_postgres_local_integration"))
    passed = dict.fromkeys(suites, 0)
    for case in ET.parse(report).iter("testcase"):
        for suite in suites.intersection(case.get("classname", "").split(".")):
            if any(case.find(tag) is not None for tag in ("skipped", "failure", "error")):
                raise SystemExit(f"Required PostgreSQL case did not pass in {suite}")
            passed[suite] += 1
    for suite, count in sorted(passed.items()):
        if not count:
            raise SystemExit(f"No PostgreSQL tests ran in {suite}")
        print(f"{suite}: {count} passed")


def main() -> None:
    if (sys.platform, os.getenv("RUNNER_KIND"), os.getenv("GITHUB_EVENT_NAME")) != (
        "linux", "github-hosted", "pull_request"
    ):
        raise SystemExit("Disposable PostgreSQL is only for GitHub-hosted Linux PR jobs")
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as tmp:
        config, report = Path(tmp) / "compose.yaml", Path(tmp) / "tests.xml"
        config.write_text(COMPOSE, encoding="utf-8")
        password = secrets.token_hex(24)
        print(f"::add-mask::{password}", flush=True)
        env = dict(os.environ, COMPOSE_FILE=str(config), COMPOSE_DISABLE_ENV_FILE="1",
                   COMPOSE_PROJECT_NAME="grigo-ci-" + secrets.token_hex(12),
                   DOCKER_HOST="unix:///var/run/docker.sock", POSTGRES_PASSWORD=password)
        env.pop("DOCKER_CONTEXT", None)

        def compose(*args: str) -> str:
            return subprocess.check_output(["docker", "compose", *args], env=env, text=True).strip()

        try:
            compose("up", "--wait", "--wait-timeout", "60", "db")
            address = compose("port", "db", "5432")
            if not re.fullmatch(r"127\.0\.0\.1:\d+", address):
                raise SystemExit("Expected a single loopback PostgreSQL binding")
            env.update(GRIGO_POSTGRES_INTEGRATION_URL=f"postgresql://grigo:{password}@{address}/grigo",
                       GRIGO_DOCKER_BACKUP_TEST="1")
            subprocess.run(["npm", "test", "--", f"--junitxml={report}"], env=env, check=True)
            require_postgres_results(report)
        finally:
            compose("down", "--timeout", "5")


if __name__ == "__main__":
    main()
