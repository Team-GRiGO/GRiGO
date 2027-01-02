from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from multiprocessing import get_context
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


def signed(user, tab="tab", provider="google"):
    browser = TestClient(app, base_url="https://studio.example.test")
    sid = user + "-" + tab
    profile = Founder(userId=user, provider=provider, name=None, profileImageUrl=None)
    with login_store() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO logins VALUES ('studio','session',?,?,?,?)",
            (digest("oauth:" + sid), provider, profile.model_dump_json(), int(time()) + 600),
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

def test_multiple_sites_atomic_domain_and_page_releases(monkeypatch):
    from types import SimpleNamespace

    import packages
    # Load the real reservation helper before replacing the module on packages.
    from packages import domains
    import packages.publish_assets  # noqa: F401
    from packages.local import db

    deployments = []

    def prepare(site, release, spec, pages, slugs):
        with db() as other:
            assert domains.unavailable(other, "other", slugs[0]) == "taken"
        if "broken" in slugs:
            raise RuntimeError("missing required asset")
        deployments.append((site, release, pages, slugs))

    monkeypatch.setattr(
        packages,
        "publish_assets",
        SimpleNamespace(
            available=lambda site, slug: True,
            prepare=prepare,
            stage=lambda site, release, spec, pages, slugs: (release, spec, pages),
            switch=lambda site, slugs, data: prepare(site, *data, slugs),
            withdraw=lambda site, slugs: None,
            PublishError=RuntimeError,
        ),
        raising=False,
    )
    owner, other = signed("first"), signed("other")
    original = open_site(owner).json()["siteId"]
    create = {"json": {"name": "작업실"}, "headers": {"Idempotency-Key": "workspace"}}
    second = owner.post("/v1/sites", **create).json()
    assert owner.post("/v1/sites", **create).json() == second
    site = second["siteId"]
    assert site != original
    assert {s["siteId"] for s in owner.get("/v1/sites").json()} == {original, site}
    root = f"/v1/sites/{site}/"
    assert other.get(root + "domains").status_code == 403
    assert other.post(root + "pages", json={"pages": []}).status_code == 403
    assert owner.get(root + "domains/api").json()["reason"] == "reserved"
    assert owner.get(root + "domains/name.grigo.site").json()["reason"] == "invalid"

    def post(path, key, data):
        return owner.post(root + path, headers={"Idempotency-Key": key}, json=data)

    assert post("generations", "create", {"prompt": A["prompt"]}).status_code == 202
    draft = owner.get(root + "draft").json()
    fields = {k: draft[k] for k in ("spec", "revision", "jobId")}
    page = {"path": "about", "title": "소개", "spec": draft["spec"]}
    assert post("pages", "duplicate", {"version": 0, "pages": [page, page]}).status_code == 422
    assert post("pages", "save", {"version": 0, "pages": [page]}).json()["changed"]
    retry = post("pages", "retry", {"version": 0, "pages": [page]})
    assert retry.status_code == 200 and retry.json()["version"] == 1
    excess = [dict(page, path=f"path-{index}") for index in range(13)]
    assert post("pages", "limit", {"version": 1, "pages": excess}).status_code == 422
    assert post("pages", "stale", {"version": 0, "pages": []}).status_code == 409
    stale = dict(fields, slug="test-atelier", pages=[], pagesVersion=0)
    assert post("releases", "stale", stale).status_code == 409
    payload = dict(fields, slug="test-atelier")
    first = post("releases", "same", payload).json()
    assert post("releases", "same", payload).json() == first
    assert len(deployments) == 1
    assert owner.get(root + "pages").json()["changed"] is False
    other_root = f"/v1/sites/{original}/"
    assert owner.get(other_root + "domains/test-atelier").json()["reason"] == "taken"
    assert (
        owner.post(
            other_root + "releases", headers={"Idempotency-Key": "other"}, json=payload
        ).status_code
        == 409
    )
    assert (
        owner.get(root + "releases/" + first["requestId"]).json()["publicUrl"]
        == "https://test-atelier.grigo.site/"
    )

    fields["revision"] += 1
    failed = post("releases", "bad", dict(fields, slug="broken", pages=[], pagesVersion=1)).json()
    state = owner.get(root + "publication?includeRequest=true").json()
    assert state["latestRequestId"] == failed["requestId"]
    assert state["status"] == "live"
    assert owner.get(root + "releases/" + state["latestRequestId"]).json()["status"] == "failed"
    assert owner.get(root + "domains").json()["primaryUrl"] == "https://test-atelier.grigo.site/"
    with db() as conn:
        assert domains.resolve(conn, "broken") is None
        assert domains.published_pages(conn, site) == [page]
    assert len(owner.get(root + "releases").json()) == 1
    assert (
        post("releases", "live", dict(fields, slug="new-atelier", pages=[], pagesVersion=1)).status_code
        == 202
    )
    history = owner.get(root + "releases").json()
    assert len(history) == 2
    assert history[0]["specHash"] == history[1]["mainSpecHash"]
    restore = {
        "expectedGeneration": 2,
        "targetGeneration": 1,
        "targetHash": history[1]["specHash"],
    }
    assert post("releases", "restore", restore).status_code == 202
    assert deployments[-1][2:] == ([page], ["new-atelier", "test-atelier"])
    assert post("unpublish", "off", {}).status_code == 200
    assert post("reopen", "fail", {"slug": "broken"}).status_code == 503
    assert owner.get(root + "publication").json()["status"] == "unpublished"
    assert post("reopen", "on", {"slug": "atelier"}).status_code == 200
    addresses = owner.get(root + "domains").json()
    assert addresses["primary"] == "atelier"
    assert addresses["primaryUrl"] == domains.url("atelier")


def test_owner_shares_daily_and_running_limits(monkeypatch):
    import jobs

    user, other = signed("user"), signed("other")
    first = open_site(user).json()["siteId"]
    second = user.post("/v1/sites", json={"name": "Second"}).json()["siteId"]
    third = user.post("/v1/sites", json={"name": "Third"}).json()["siteId"]
    independent = open_site(other).json()["siteId"]
    monkeypatch.setattr(jobs, "finish", lambda *args: None)

    def generate(site, key):
        client = other if site == independent else user
        return client.post(
            f"/v1/sites/{site}/generations",
            headers={"Idempotency-Key": key},
            json={"prompt": A["prompt"]},
        )

    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    assert generate(first, "one").status_code == 202
    assert generate(first, "one").status_code == 202
    assert generate(second, "two").status_code == 429
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "10")
    assert generate(second, "two").status_code == 202
    assert generate(third, "three").status_code == 429
    assert generate(independent, "other").status_code == 202


@pytest.mark.parametrize("accounts", [5, 10])
def test_generation_capacity_and_replays_across_owners(monkeypatch, accounts):
    """Hold real API jobs at a synthetic provider, then replay each from another tab."""
    from threading import Event, Lock
    from time import perf_counter

    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    waiting, release, lock = Event(), Event(), Lock()
    entered, sent = {}, {}

    def generate(prompt, **kwargs):
        with lock:
            entered.setdefault(prompt, []).append(perf_counter())
            if len(entered[prompt]) > 1:
                raise AssertionError("replay reached the provider twice")
            if len(entered) == accounts:
                waiting.set()
        if not release.wait(60):
            raise TimeoutError("synthetic provider was not released")
        return A["spec"]

    monkeypatch.setattr("workers.ai.provider.generate", generate)
    clients = [signed(f"owner-{i}") for i in range(accounts)]
    tabs = [signed(f"owner-{i}", "retry") for i in range(accounts)]
    paths = [f"/v1/sites/{open_site(c).json()['siteId']}/generations" for c in clients]
    assert len(set(paths)) == accounts
    prompts = [f"trial page {i}" for i in range(accounts)]

    def request(client, i, key="same"):
        return client.post(paths[i], json={"prompt": prompts[i]}, headers={"Idempotency-Key": key})

    def first(i):
        sent[prompts[i]] = perf_counter()
        return request(clients[i], i)

    with ThreadPoolExecutor(accounts) as pool:
        original = [pool.submit(first, i) for i in range(accounts)]
        try:
            assert waiting.wait(30)
            public = TestClient(runtime)
            start = perf_counter()
            page = public.get("/sites/founder-b")
            public_ms = (perf_counter() - start) * 1000
            assert page.status_code == 200 and page.json()["releaseId"] == "v1"
            replay = [request(tab, i) for i, tab in enumerate(tabs)]
            assert all(r.status_code == 202 for r in replay)
            limited = [request(tab, i, "other") for i, tab in enumerate(tabs)]
            assert all(r.status_code == 429 and r.json()["detail"] == "Daily generation limit reached"
                       for r in limited)
        finally:
            release.set()

    assert all(len(entered[prompt]) == 1 for prompt in prompts)
    for i, future in enumerate(original):
        response = future.result()
        assert response.status_code == 202
        job = response.json()["jobId"]
        assert replay[i].json()["jobId"] == job
        assert clients[i].get(f"{paths[i]}/{job}").json()["status"] == "succeeded"
    assert len({r.json()["jobId"] for r in replay}) == accounts
    max_ms = max(entered[p][0] - sent[p] for p in prompts) * 1000
    print(f"mock accounts={accounts} calls={sum(map(len, entered.values()))} "
          f"replays={len(replay)} daily_429={len(limited)} "
          f"max_request_to_provider_ms={max_ms:.1f} public_200_ms={public_ms:.1f}")


def test_reopen_stages_without_lock_and_rechecks_state(monkeypatch):
    import packages
    from types import SimpleNamespace
    from packages.local import db, put

    client = signed("owner")
    site = open_site(client).json()["siteId"]
    root = f"/v1/sites/{site}/"
    switched = []
    staged = []
    deadline = time() + 120

    def stage(*args):
        # This would time out if reopen still held the global writer lock.
        with db() as conn:
            if not staged:
                put(conn, site, "publication", "reopenUntil", deadline + 1)
        staged.append(args)
        return "ready"

    monkeypatch.setattr(
        packages,
        "publish_assets",
        SimpleNamespace(
            stage=stage,
            switch=lambda *args: switched.append(args),
            PublishError=RuntimeError,
        ),
        raising=False,
    )
    with db() as conn:
        put(conn, site, "active", "current", {"releaseId": "r1", "spec": A["spec"]})
        put(conn, site, "publication", "reopenUntil", deadline)

    def reopen():
        return client.post(
            root + "reopen",
            headers={"Idempotency-Key": "same"},
            json={"slug": "example"},
        )

    assert reopen().status_code == 409
    assert not switched
    assert reopen().status_code == 200
    assert reopen().status_code == 200
    assert len(staged) == 2 and len(switched) == 1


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
    assert outsider.get("/v1/sites").status_code == 403
    assert outsider.post("/v1/sites", json={"name": "studio"}).status_code == 403
    assert outsider.get(f"/v1/sites/{kept}/collect").status_code == 403
    job = outsider.post(f"/v1/sites/{kept}/generations", headers={"Idempotency-Key": "k"}, json={"prompt": A["prompt"]})
    assert job.status_code == 403
    # A signed-in member is out as soon as the ID is gone, and an empty list lets in only A/B.
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", "")
    assert member.get(f"/v1/sites/{site}/collect").status_code == 403
    assert founder.get("/v1/sites/founder-a/collect").status_code == 200
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", "outsider")
    assert open_site(outsider).json()["siteId"] == kept


def test_daily_service_limit_is_shared_and_identical_retries_keep_their_job(monkeypatch):
    from packages.local import db

    owners = [f"approved-{i}" for i in range(5)]
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", ",".join(owners))
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    monkeypatch.setenv("GRIGO_DAILY_TOTAL_JOB_LIMIT", "2")
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    clients = [signed(user) for user in owners]
    paths = [f"/v1/sites/{open_site(client).json()['siteId']}/generations" for client in clients]

    def create(i, key="same"):
        return clients[i].post(paths[i], headers={"Idempotency-Key": key}, json={"prompt": "demo"})

    with ThreadPoolExecutor(len(owners)) as pool:
        first = list(pool.map(create, range(len(owners))))
    assert sorted(response.status_code for response in first) == [202, 202, 429, 429, 429]
    for i, response in enumerate(first):
        replay = create(i)
        assert (replay.status_code, replay.json()) == (response.status_code, response.json())
    with db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM records WHERE kind='job'").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM records WHERE kind='job-key'").fetchone()[0] == 2
    # Rejected requests reserved nothing. Increasing only the shared cap
    # admits a different owner but still rejects a second job for the first.
    monkeypatch.setenv("GRIGO_DAILY_TOTAL_JOB_LIMIT", "3")
    winner = next(i for i, response in enumerate(first) if response.status_code == 202)
    loser = next(i for i, response in enumerate(first) if response.status_code == 429)
    assert create(winner, "new").status_code == 429
    assert create(loser).status_code == 202


@pytest.mark.parametrize("provider", ["google", "kakao"])
def test_removing_team_access_blocks_existing_sessions_and_replays(monkeypatch, provider):
    member = signed("member", provider=provider)
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", "member")
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    site = open_site(member).json()["siteId"]
    root = f"/v1/sites/{site}"
    request = {"json": {"prompt": "demo"}, "headers": {"Idempotency-Key": "same"}}
    first = member.post(root + "/generations", **request)
    assert first.status_code == 202
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", "")
    assert member.get("/v1/auth/me").json()["userId"] == "member"
    assert member.post(root + "/generations", **request).status_code == 403
    assert member.post(root + "/questions", json={"prompt": "demo"}).status_code == 403
    assert member.post(root + "/forms/proposal", json={"request": "demo", "spec": A["spec"]}).status_code == 403
    assert member.get(root + "/draft").status_code == 403
    assert TestClient(runtime).get("/sites/founder-b").status_code == 200
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", "member")
    assert member.post(root + "/generations", **request).json() == first.json()


def test_interrupted_switch_rolls_back_before_retry(monkeypatch, caplog):
    from packages import edge_recovery, publish_assets
    from packages.local import db, get, put
    from releases import edge_switch, pending_request, ensure_idle

    site = "founder-test"
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "test")
    previous = publish_assets._json({"owner": publish_assets._owner(site), "data": "before"}).decode()
    live = {"old": previous}
    target = publish_assets._json({"owner": publish_assets._owner(site), "data": "new"}).decode()

    def store(action, **args):
        if action == "describe-key-value-store":
            return {"ETag": "etag"}
        if action == "get-key":
            return {"Value": live[args["Key"]]} if args["Key"] in live else None
        assert action == "update-keys" and args["IfMatch"] == "etag"
        for item in args.get("Puts", []):
            live[item["Key"]] = item["Value"]
        for item in args.get("Deletes", []):
            live.pop(item["Key"])

    monkeypatch.setattr(publish_assets, "_store", store)
    names = ["old", "new"]
    batch = ("etag", [{"Key": slug, "Value": target} for slug in names], {"old": previous, "new": None})
    with pytest.raises(RuntimeError, match="archive"):
        with db() as conn:
            put(conn, site, "release-pending", "current", "job")
            put(conn, site, "release", "job", {"status": "pending"})
            put(conn, site, "release-input", "job", {"baseGeneration": 0})
            edge_switch(conn, site, names, "job", lambda: publish_assets.switch(site, names, batch))
            raise RuntimeError("archive")
    assert live == dict.fromkeys(names, target)
    with pytest.raises(RuntimeError, match="five minutes"):
        edge_recovery.recover(site)
    monkeypatch.setattr(edge_recovery.time, "time", lambda: 9999999999)
    edge_recovery.recover(site, automatic=True)
    assert "EDGE_RECOVERY_REQUIRED" in caplog.text and "state=target" in caplog.text
    assert live == dict.fromkeys(names, target)
    edge_recovery.recover(site)
    edge_recovery.recover(site)
    assert live == {"old": previous}
    with db() as conn:
        ensure_idle(conn, site)
        assert pending_request(conn, site) is None
        assert get(conn, "studio", "edge-reservation", "new") is None


def test_workspace_and_alias_limits(monkeypatch):
    from packages import domains, workspaces, edge_recovery
    from packages.local import db, put
    from fastapi import HTTPException

    monkeypatch.delenv("GRIGO_PUBLISH_STACK", raising=False)
    with db() as conn:
        for i in range(9):
            workspaces.create_workspace(conn, "person", "default", str(i))
        with pytest.raises(HTTPException, match="SITE_LIMIT"):
            workspaces.create_workspace(conn, "person", "default", "excess")
        for slug in ["one", "two", "three", "four", "five"]:
            domains.bind(conn, "default", domains.requested(conn, "default", slug))
        assert domains.unavailable(conn, "default", "six") == "limit"
        assert domains.requested(conn, "default", "one")[0] == "one"
        put(conn, "default", "publication", "reopenUntil", 100)
    edge_recovery.release_alias("default", "one")
    with db() as conn:
        assert domains.unavailable(conn, "other", "one") is None
        assert domains.unavailable(conn, "default", "six") is None


def test_rejected_switch_releases_site_but_timeout_retains_reservation(monkeypatch):
    import subprocess
    from packages import publish_assets
    from packages.local import db, get
    from releases import edge_switch

    site = "founder-conditional"
    value = publish_assets._json({"owner": publish_assets._owner(site)}).decode()
    plan = ("etag", [{"Key": "slug", "Value": value}], {"slug": None})

    def store(action, **kwargs):
        if action == "describe-key-value-store":
            return {"ETag": "etag"}
        if action == "update-keys":
            raise problem

    monkeypatch.setattr(publish_assets, "_store", store)
    for problem in [publish_assets.PublishError("rejected"), subprocess.TimeoutExpired("aws", 25)]:
        from fastapi import HTTPException

        with pytest.raises((publish_assets.PublishError, HTTPException)):
            with db() as conn:
                edge_switch(conn, site, ["slug"], "job", lambda: publish_assets.switch(site, ["slug"], plan))
        with db() as conn:
            reserved = get(conn, "studio", "edge-reservation", "slug")
            assert reserved == (site if isinstance(problem, subprocess.TimeoutExpired) else None)

    from packages.edge_recovery import recover
    with db() as conn:
        journal = get(conn, site, "edge-switch", "current")
    monkeypatch.setattr("time.time", lambda: journal["started"] + 301)
    recover(site, automatic=True)
    with db() as conn:
        assert get(conn, site, "edge-switch", "current") is None
        assert get(conn, "studio", "edge-reservation", "slug") is None


def check_dashboards(sites, private):
    """Reopen existing synthetic sessions without creating new logins or sites."""
    public = TestClient(runtime)
    assert public.get("/sites/" + private).status_code == 404
    assert TestClient(app).get("/v1/sites").status_code == 401
    for i, site in enumerate(sites):
        browser = TestClient(app, base_url="https://studio.example.test")
        browser.cookies.set("grigo_founder", f"dashboard-{i}-tab")
        rows = browser.get("/v1/sites").json()
        assert all(set(row) == {"siteId", "name"} for row in rows)
        expected = {site} if i else {site, private}
        assert {row["siteId"] for row in rows} == expected
        root = f"/v1/sites/{site}/"
        assert browser.get(root + "collect").json() == {"collect": bool(i)}
        live = public.get("/sites/" + site).json()
        assert set(live) == {"siteId", "releaseId", "spec", "collect"}
        assert live["collect"] == bool(i)
        assert live["spec"] == A["spec"]
        assert browser.get(root + "draft").json()["spec"]["blocks"][0]["text"] == f"초안 {i}"
        for path in ("report", "report/detail"):
            totals = browser.get(root + path).json()["dailyVisitors"]
            assert sum(totals) == i + 1
        other = f"/v1/sites/{sites[1 - i]}/"
        for path in ("draft", "report", "report/detail", "collect"):
            assert browser.get(other + path).status_code == 403
        assert browser.post(other + "collect", json={"collect": bool(i)}).status_code == 403


def test_dashboard_isolation_and_collection_after_restart(monkeypatch):
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "")
    # Child imports may reload a local .env after pytest has cleared the variable.
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", "dashboard-0,dashboard-1")
    owners = [signed(f"dashboard-{i}") for i in range(2)]
    sites = [open_site(owner).json()["siteId"] for owner in owners]
    private = owners[0].post("/v1/sites", json={"name": "저장 중"}).json()["siteId"]
    assert owners[1].get(f"/v1/sites/{private}/draft").status_code == 403
    public = TestClient(runtime)
    for i, (owner, site) in enumerate(zip(owners, sites)):
        root = f"/v1/sites/{site}/"
        assert owner.post(
            root + "generations", json={"prompt": A["prompt"]}, headers={"Idempotency-Key": "new"}
        ).status_code == 202
        draft = owner.get(root + "draft").json()
        publish = {k: draft[k] for k in ("jobId", "revision", "spec")}
        assert owner.post(
            root + "releases", json=publish, headers={"Idempotency-Key": "open"}
        ).status_code == 202
        url = "/sites/" + site
        live = public.get(url).json()
        saved = owner.get(root + "draft").json()
        changes = {k: saved[k] for k in ("jobId", "revision", "spec", "version")}
        changes["spec"]["blocks"][0]["text"] = f"초안 {i}"
        assert owner.post(root + "draft", json=changes).status_code == 200
        visit = {
            "consent": True,
            "eventId": "first", "visitorId": "one", "type": "visit", "releaseId": live["releaseId"]
        }
        # The same browser and event ID occur on both sites. Retries count only once per site.
        for _ in range(2):
            assert public.post(url + "/events", json=visit).status_code == 204
        if i == 0:
            assert owner.post(root + "collect", json={"collect": False}).status_code == 200
        second = {**visit, "eventId": "second", "visitorId": "two"}
        assert public.post(url + "/events", json=second).status_code == (204 if i else 403)

    check_dashboards(sites, private)
    # A fresh interpreter has neither app's in-memory state. Keep only the temporary DB.
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as process:
        process.submit(check_dashboards, sites, private).result(timeout=30)
    print("owners=2 visitors=1,2 collect=off,on cross_access=403 private=404 restart=ok")
