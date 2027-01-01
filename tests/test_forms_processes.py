"""The public server on its own: real processes, real HTTP, and the management API switched off."""

import json
import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pytest

from packages.sitespec import A

ROOT = Path(__file__).resolve().parents[1]
FORM = {
    "title": "상담 신청", "purpose": "상담 안내", "submitLabel": "보내기", "doneMessage": "연락드릴게요.",
    "fields": [{"id": "email", "type": "email", "label": "이메일", "required": True}],
}


def audited_runtime():
    """Uvicorn factory in the child. Even a swallowed outbound call fails the test."""
    log = Path(os.environ["GRIGO_DATA"]) / "runtime-attempts"
    log.touch()

    def deny_network(event, args):
        if event in ("socket.connect", "socket.sendto") and args[0].family in (socket.AF_INET, socket.AF_INET6):
            with log.open("a", encoding="ascii") as stream:
                stream.write(event + "\n")
            raise OSError("outbound connections disabled in runtime test")

    sys.addaudithook(deny_network)
    sys.path.insert(0, str(ROOT / "apps/runtime-api"))
    from runtime import app

    return app


@contextmanager
def server(kind, folder, *, publish_delay=0, trial_payments=False):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GRIGO_", "AWS_", "OPENAI_"))}
    env |= {"GRIGO_DATA": str(folder), "GRIGO_DELAY": "0", "GRIGO_PUBLISH_DELAY": str(publish_delay),
            "GRIGO_AI_MODE": "mock", "GRIGO_AUTH_MODE": "mock", "GRIGO_FOUNDER_AUTH_MODE": "mock",
            "PYTHON_DOTENV_DISABLED": "1", "AWS_EC2_METADATA_DISABLED": "true", "NO_PROXY": "127.0.0.1"}
    if trial_payments:
        env.update(GRIGO_STORAGE="sqlite", GRIGO_TRIAL_PAYMENTS="1")
    app = (["main:app", "--app-dir", "apps/control-api"] if kind == "control"
           else ["test_forms_processes:audited_runtime", "--factory", "--app-dir", "tests"])
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", *app, "--host", "127.0.0.1", "--port", str(port), "--log-level", "error"],
        cwd=ROOT, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(150):
            try:
                urlopen(url + "/health", timeout=1).close()
                break
            except (URLError, OSError):
                assert process.poll() is None, "server stopped"
                time.sleep(0.1)
        else:
            pytest.fail("server did not start")
        yield url
    finally:
        process.kill()
        process.wait(10)
    if kind == "runtime":
        assert (folder / "runtime-attempts").read_bytes() == b""


def call(url, body=None, key="k"):
    headers = {"Authorization": "Bearer dev-a", "Content-Type": "application/json", "Idempotency-Key": key}
    request = Request(url, json.dumps(body).encode() if body is not None else None, headers)
    try:
        with urlopen(request, timeout=10) as reply:
            return reply.status, json.load(reply)
    except HTTPError as error:
        return error.code, json.load(error)


def until(check):
    for _ in range(100):
        if value := check():
            return value
        time.sleep(0.1)
    pytest.fail("timed out")


def test_public_server_takes_submissions_while_management_is_down(tmp_path):
    with server("runtime", tmp_path) as public:
        with server("control", tmp_path) as control:
            site = control + "/v1/sites/founder-a/"

            def publish(form, key):
                draft = call(site + "draft")[1]
                body = {"jobId": draft["jobId"], "revision": draft["revision"], "spec": draft["spec"] | {"form": form}}
                assert call(site + "releases", body, key)[0] == 202
                until(lambda: call(public + "/sites/founder-a")[1].get("spec", {}).get("form", {}).get("title") == form["title"])

            assert call(site + "generations", {"prompt": A["prompt"]}, "make")[0] == 202
            until(lambda: call(site + "draft")[0] == 200)
            publish(FORM, "p1")
            assert call(site + "forms", {"open": True})[0] == 200
            page = call(public + "/sites/founder-a")[1]
        # The management API is gone. 10 sends at the same time, then one more.
        with pytest.raises(OSError) as down:  # refused, or reset while Windows closes it
            urlopen(control + "/health", timeout=5)
        assert not isinstance(down.value, HTTPError)  # no answer at all
        entry = {"formVersion": page["formVersion"], "answers": {"email": "test@example.com"}, "consent": True}
        target = public + "/sites/founder-a/submissions"
        with ThreadPoolExecutor(10) as pool:
            replies = list(pool.map(lambda _: call(target, entry, "one"), range(10)))
        replies.append(call(target, entry, "one"))
        assert {status for status, _ in replies} == {201}
        assert len({body["submissionId"] for _, body in replies}) == 1
        with server("control", tmp_path) as control:
            site = control + "/v1/sites/founder-a/"
            def listed():
                return [i["submissionId"] for i in call(site + "submissions")[1]["items"]]
            assert listed() == [replies[0][1]["submissionId"]]
            # A tab opened before the founder closed the form.
            call(site + "forms", {"open": False})
            assert call(target, entry, "two")[0] == 403
            publish(FORM | {"title": "새 상담"}, "p2")
            first = call(site + "releases")[1][-1]
            back = {"expectedGeneration": 2, "targetGeneration": 1, "targetHash": first["specHash"]}
            assert call(site + "releases", back, "back")[0] == 202
            until(lambda: call(public + "/sites/founder-a")[1]["spec"]["form"]["title"] == FORM["title"])
            assert listed() == [replies[0][1]["submissionId"]]
