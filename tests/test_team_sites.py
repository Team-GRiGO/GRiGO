from concurrent.futures import ThreadPoolExecutor
from time import time

import pytest
from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime

from packages.login import Founder, digest, login_store
from packages.sitespec import A
from packages.team_sites import issue, redeem


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    for slot in ("A", "B"):
        monkeypatch.delenv("GRIGO_FOUNDER_" + slot + "_USER_ID", raising=False)


def signed(user, tab="tab"):
    browser = TestClient(app, base_url="https://studio.example.test")
    sid = user + "-" + tab
    profile = Founder(userId=user, provider="google", name=None, profileImageUrl=None)
    with login_store() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO logins VALUES ('studio','session',?,'google',?,?)",
            (digest("oauth:" + sid), profile.model_dump_json(), int(time()) + 600),
        )
    browser.cookies.set("grigo_founder", sid)
    return browser


def accept(client, token):
    return client.post("/v1/auth/invite", json={"token": token})


def test_assignment(monkeypatch):
    token = issue()
    assert accept(TestClient(app), token).status_code == 401
    one, two = signed("one"), signed("two")
    assert one.get("/v1/auth/me").json()["siteId"] is None
    assert one.get("/v1/sites/founder-a/draft").status_code == 403
    assert accept(one, token).status_code == 200
    site = one.get("/v1/auth/me").json()["siteId"]
    assert site and site not in ("founder-a", "founder-b")
    assert accept(two, token).status_code == 403
    assert signed("one", "again").get("/v1/auth/me").json()["siteId"] == site
    monkeypatch.setenv("GRIGO_FOUNDER_A_USER_ID", "one")
    assert one.get("/v1/auth/me").json()["siteId"] == "founder-a"
    monkeypatch.setenv("GRIGO_FOUNDER_B_USER_ID", "one")
    assert one.get("/v1/auth/me").json()["siteId"] is None
    unused = issue()
    assert accept(one, unused).status_code == 403
    assert accept(two, unused).status_code == 200
    monkeypatch.delenv("GRIGO_FOUNDER_A_USER_ID")
    assert accept(one, token).json()["siteId"] == "founder-b"


def test_parallel_tabs_and_single_use(monkeypatch):
    from packages import team_sites

    token = issue()
    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(lambda _: redeem("same", token), range(2)))
    assert ids[0] == ids[1]
    other = issue()
    browsers = [signed("a"), signed("b")]
    with ThreadPoolExecutor(2) as pool:
        assert sorted(
            pool.map(lambda client: accept(client, other).status_code, browsers)
        ) == [200, 403]
    expired = issue()
    monkeypatch.setattr(team_sites, "time", lambda: time() + 86401)
    assert accept(signed("late"), expired).status_code == 403


def test_two_owners_publish_and_rename():
    owners = [signed("first"), signed("second")]
    sites = [accept(client, issue()).json()["siteId"] for client in owners]
    assert sites[0] != sites[1]
    public = TestClient(runtime)

    def create(i):
        site = sites[i]
        root = "/v1/sites/" + site + "/"
        mine, other = owners[i], owners[1 - i]

        def post(path, payload, key):
            return mine.post(
                root + path, json=payload, headers={"Idempotency-Key": key}
            )

        assert public.get("/sites/" + site).status_code == 404
        receipt = post("generations", {"prompt": A["prompt"]}, "same-key")
        assert receipt.status_code == 202
        job = receipt.json()["jobId"]
        attached = mine.post(
            root + "files?name=team.txt",
            content=b"private",
            headers={"Idempotency-Key": "attach"},
        )
        assert attached.status_code == 201
        assert (
            other.post(
                f"/v1/sites/{sites[1 - i]}/generations",
                json={"prompt": A["prompt"], "fileIds": [attached.json()["fileId"]]},
                headers={"Idempotency-Key": "steal"},
            ).status_code
            == 422
        )
        spec = mine.get(root + "draft").json()
        spec["spec"]["blocks"][0]["text"] = "Team " + str(i)
        for path in ("draft", "generations/" + job, "releases", "collect", "report"):
            assert other.get(root + path).status_code == 403
        for path in (
            "draft",
            "releases",
            "generations",
            "generations/" + job + "/edits",
            "collect",
        ):
            assert (
                other.post(
                    root + path, json={}, headers={"Idempotency-Key": "no"}
                ).status_code
                == 403
            )
        assert (
            other.post(
                root + "files?name=note.txt",
                content=b"x",
                headers={"Idempotency-Key": "no"},
            ).status_code
            == 403
        )
        assert (
            post(
                "draft",
                {k: spec[k] for k in ("jobId", "spec", "version", "revision")},
                "save",
            ).status_code
            == 200
        )
        # Editing must use this job's saved content and revision.
        assert (
            post(
                "generations/" + job + "/edits",
                {
                    "revision": spec["revision"],
                    "spec": spec["spec"],
                    "request": "새 제목 " + str(i),
                },
                "edit",
            ).status_code
            == 202
        )
        spec = mine.get(root + "draft").json()
        assert spec["jobId"] != job
        body = {k: spec[k] for k in ("jobId", "revision", "spec")}
        published = post("releases", body, "first")
        assert published.status_code == 202
        live = public.get("/sites/" + site).json()
        assert live["spec"] == spec["spec"]
        assert (
            other.get(root + "releases/" + published.json()["requestId"]).status_code
            == 403
        )
        assert post("collect", {"collect": i == 1}, "collect").status_code == 200
        return live

    with ThreadPoolExecutor(2) as pool:
        before = list(pool.map(create, range(2)))
    assert before[0]["spec"] != before[1]["spec"]
    for i, client in enumerate(owners):
        site = sites[i]
        root = f"/v1/sites/{site}/"
        assert public.get("/sites/" + site).json()["collect"] == (i == 1)
        event = dict(
            eventId="same-visit",
            visitorId="same-browser",
            type="visit",
            releaseId=before[i]["releaseId"],
        )
        assert public.post("/sites/" + site + "/events", json=event).status_code == (
            204 if i else 403
        )
        assert client.get(root + "report").json()["dailyVisitors"][-1] == int(i)
        saved = client.get(root + "draft").json()
        body = {k: saved[k] for k in ("jobId", "revision", "spec")}
        body["spec"]["siteName"] = "Team " + str(i)
        body["version"] = saved["version"]
        assert client.post(root + "draft", json=body).status_code == 200
        assert public.get("/sites/" + site).json()["spec"] == before[i]["spec"]
        body.pop("version")
        result = client.post(
            root + "releases", headers={"Idempotency-Key": "rename"}, json=body
        )
        assert result.status_code == 202
        completed = client.get(root + "releases/" + result.json()["requestId"]).json()
        assert completed["publicUrl"].endswith("?site=" + site)
        assert public.get("/sites/" + site).json()["spec"] == body["spec"]
        assert len(client.get(root + "releases").json()) == 2
