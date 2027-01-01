from concurrent.futures import ThreadPoolExecutor
from time import time

import pytest
from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime

from packages.admin_login import Operator, operator
from packages.login import Founder, digest, login_store
from packages.sitespec import A
from packages.workspaces import ensure


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    for slot in ("A", "B"):
        monkeypatch.delenv("GRIGO_FOUNDER_" + slot + "_USER_ID", raising=False)
    monkeypatch.delenv("GRIGO_TEAM_USER_IDS", raising=False)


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


def open_site(client):
    return client.post("/v1/auth/site")


def test_workspace_is_created_once_per_account(monkeypatch):
    assert open_site(TestClient(app)).status_code == 401
    one, two = signed("one"), signed("two")
    # Signing in alone creates nothing.
    assert one.get("/v1/auth/me").json()["siteId"] is None
    assert one.get("/v1/sites/founder-a/draft").status_code == 403
    site = open_site(one).json()["siteId"]
    assert site and site not in ("founder-a", "founder-b")
    assert open_site(one).json()["siteId"] == site
    assert signed("one", "again").get("/v1/auth/me").json()["siteId"] == site
    assert open_site(two).json()["siteId"] != site
    # An A/B assignment wins, and a conflicting one never gets a workspace.
    monkeypatch.setenv("GRIGO_FOUNDER_A_USER_ID", "one,three")
    assert open_site(one).json()["siteId"] == "founder-a"
    assert open_site(signed("three")).json()["siteId"] == "founder-a"
    monkeypatch.setenv("GRIGO_FOUNDER_B_USER_ID", "one")
    assert one.get("/v1/auth/me").json()["siteId"] is None
    assert open_site(one).status_code == 403


def test_parallel_tabs_share_one_workspace():
    with ThreadPoolExecutor(4) as pool:
        assert len(set(pool.map(ensure, ["same"] * 8))) == 1


def test_operator_sees_and_blocks_one_workspace(monkeypatch):
    owner, other = signed("one"), signed("two")
    sites = [open_site(client).json()["siteId"] for client in (owner, other)]
    app.dependency_overrides[operator] = lambda: Operator(userId="op", role="admin")
    try:
        admin = TestClient(app)
        listed = [s["siteId"] for s in admin.get("/v1/admin/overview").json()["sites"]]
        assert listed[:2] == ["founder-a", "founder-b"] and set(listed[2:]) == set(sites)
        body = {"target": "ai", "blocked": True, "siteId": sites[0], "reason": "test"}
        assert admin.post(
            "/v1/admin/controls", json=body, headers={"Idempotency-Key": "stop"}
        ).status_code == 200
        assert admin.get("/v1/admin/tasks", params={"siteId": sites[0]}).json() == []
    finally:
        app.dependency_overrides.pop(operator)
    codes = [
        client.post(
            f"/v1/sites/{site}/generations",
            json={"prompt": A["prompt"]},
            headers={"Idempotency-Key": "go"},
        ).status_code
        for client, site in zip((owner, other), sites)
    ]
    assert codes == [503, 202]


def test_owner_takes_down_and_reopens_a_workspace():
    owner, other = signed("one"), signed("two")
    site = open_site(owner).json()["siteId"]
    open_site(other)
    root = f"/v1/sites/{site}/"
    public = TestClient(runtime)

    def post(client, path, key, **kwargs):
        return client.post(root + path, headers={"Idempotency-Key": key}, **kwargs)

    assert owner.get(root + "publication").json()["status"] == "never"
    assert post(owner, "generations", "make", json={"prompt": A["prompt"]}).status_code == 202
    saved = owner.get(root + "draft").json()
    body = {k: saved[k] for k in ("jobId", "revision", "spec")}
    assert post(owner, "releases", "publish", json=body).status_code == 202
    assert owner.get(root + "publication").json()["status"] == "live"
    live = public.get("/sites/" + site).json()

    # Another founder can neither read nor change it.
    assert other.get(root + "publication").status_code == 403
    for path in ("unpublish", "reopen"):
        assert post(other, path, "steal").status_code == 403
    assert public.get("/sites/" + site).json() == live

    assert post(owner, "unpublish", "down").status_code == 200
    assert owner.get(root + "publication").json()["reopenUntil"]
    closed = public.get("/sites/" + site)
    assert (closed.status_code, closed.json()) == (503, {"errorCode": "SITE_UNPUBLISHED"})
    assert post(owner, "reopen", "up").status_code == 200
    assert public.get("/sites/" + site).json() == live


def test_two_owners_publish_and_rename():
    owners = [signed("first"), signed("second")]
    sites = [open_site(client).json()["siteId"] for client in owners]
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
            consent=True,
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


def test_personal_workspace_funnel_and_approval(monkeypatch):
    from packages.local import db,put
    from packages.visits import Event,record,visit_store

    owner, other = signed("one"), signed("two")
    site = open_site(owner).json()["siteId"]
    open_site(other)
    root = f"/v1/sites/{site}/"
    title, button, card = A["spec"]["blocks"]
    spec = {**A["spec"], "blocks":[title,card,button]}
    with db() as c:
        put(c,site,"active","current",dict(siteId=site,releaseId="r1",spec=spec))
    with visit_store() as c:
        for n in range(30):
            for seq,block in enumerate([None,"title"]):
                record(c,site,Event(eventId=f"e{n}-{seq}",visitId=f"v{n}",visitorId="same",
                    releaseId="r1",consent=True,sequence=seq,blockId=block,device="mobile",
                    source="external",type="visit" if not seq else "seen"))
    for path in ["credits","journey?base=r1&days=7",f"reports/visits-{site}/proposal?base=r1"]:
        assert other.get(root+path).status_code==403
    for days in (7,30):
        data=owner.get(root+f"journey?base=r1&days={days}").json()
        assert data["devices"]=={"mobile":30} and data["sources"]=={"external":30}
        assert data["move"] is None
    assert owner.get(root+"journey?base=r1&days=1&yesterday=true").json() is None
    url = root + f"reports/visits-{site}/proposal?base=r1"
    assert owner.get(url).status_code == 409
    with visit_store() as c:
        from datetime import datetime, timedelta
        from packages.visits import KST

        yesterday = (datetime.now(KST).date() - timedelta(days=1)).isoformat()
        for i in range(9):
            record(c, site, Event(eventId=f"prior{i}", visitorId=f"prior{i}",
                                  releaseId="r1", consent=True, type="visit"))
        c.execute("UPDATE visits SET day=? WHERE site=? AND event_id LIKE 'prior%'", (yesterday, site))
    offer = owner.get(url).json()
    approval={k:offer[k] for k in ("proposalId","candidateHash","baseRelease")}
    assert owner.post(root+"releases",headers={"Idempotency-Key":"approve"},json=approval).status_code==202
    assert owner.get(root+"journey?base=r1&days=7").status_code==409
    assert TestClient(runtime).get("/sites/"+site).json()["spec"]["blocks"][1]==button


def test_only_the_approved_team_uses_the_management_api(monkeypatch):
    member, outsider, founder = signed("member"), signed("outsider"), signed("founder")
    kept = open_site(outsider).json()["siteId"]  # had a workspace before the rule
    monkeypatch.setenv("GRIGO_FOUNDER_A_USER_ID", "founder")
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", " member ,")
    site = open_site(member).json()["siteId"]
    assert member.get(f"/v1/sites/{site}/collect").status_code == 200
    assert founder.get("/v1/sites/founder-a/collect").status_code == 200
    # Others can still sign in and read the ID to send to the operator.
    assert outsider.get("/v1/auth/me").json()["userId"] == "outsider"
    assert open_site(outsider).status_code == 403
    assert outsider.get(f"/v1/sites/{kept}/collect").status_code == 403
    job = outsider.post(f"/v1/sites/{kept}/generations", headers={"Idempotency-Key": "k"}, json={"prompt": A["prompt"]})
    assert job.status_code == 403
    # A signed-in member is out as soon as the ID is gone, and an empty list lets in only A/B.
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", "")
    assert member.get(f"/v1/sites/{site}/collect").status_code == 403
    assert founder.get("/v1/sites/founder-a/collect").status_code == 200
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", "outsider")
    assert open_site(outsider).json()["siteId"] == kept
