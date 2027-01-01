"""M01–06 through both ASGI apps with temporary storage, mock login and mock AI."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event
from unittest.mock import Mock

from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime

from packages.sitespec import A, B
from workers.ai import edit, provider


def login(client, prefix, provider_name):
    start = client.get(f"{prefix}/{provider_name}/start")
    assert start.status_code == 307
    assert client.get(start.headers["location"]).status_code == 307
    session = client.get(prefix + "/me").json()
    assert session["provider"] == provider_name
    return session


def publish(studio, site, body):
    path = f"/v1/sites/{site}/releases"
    receipt = studio.post(path, json=body, headers={"Idempotency-Key": "publish"})
    assert receipt.status_code == 202 and receipt.json()["status"] == "pending"
    result = studio.get(path + "/" + receipt.json()["requestId"]).json()
    assert result["status"] == "live" and result["publicUrl"].endswith("/?site=" + site)
    return result["releaseId"]


def check_public_b(visitor, release, spec, session):
    for _ in range(10):
        page = visitor.get("/sites/founder-b")
        assert page.status_code == 200
        assert page.json()["releaseId"] == release and page.json()["spec"] == spec
        assert page.json()["login"] is True
    assert visitor.get("/auth/me").json() == session


def test_founder_handoff_and_public_versions(monkeypatch):
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "")
    monkeypatch.setenv("GRIGO_PUBLIC_ORIGIN", "https://public.example.test")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    studio = TestClient(app, follow_redirects=False)
    visitor = TestClient(runtime, follow_redirects=False)
    a, b = "/v1/sites/founder-a/", "/v1/sites/founder-b/"

    # M01–02. Hold A's generation while the same browser signs in as B.
    entered, resume = Event(), Event()
    generate = provider.generate

    def delayed(*args, **kwargs):
        entered.set()
        assert resume.wait(30)
        return generate(*args, **kwargs)

    create_call, edit_call = Mock(side_effect=delayed), Mock(wraps=edit.edit)
    monkeypatch.setattr(provider, "generate", create_call)
    monkeypatch.setattr(edit, "edit", edit_call)
    assert login(studio, "/v1/auth", "google")["siteId"] == A["siteId"]
    tab = TestClient(app)
    tab.cookies.update(studio.cookies)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(
            tab.post, a + "generations", json={"prompt": A["prompt"]},
            headers={"Idempotency-Key": "create"},
        )
        try:
            assert entered.wait(10)
            assert login(studio, "/v1/auth", "kakao")["siteId"] == B["siteId"]
            assert studio.get(a + "draft").status_code == 403
        finally:
            resume.set()
        receipt = first.result(timeout=10)
    assert receipt.status_code == 202
    job = a + "generations/" + receipt.json()["jobId"]
    assert studio.get(job).status_code == 403

    # M03–05. Reading a comparison leaves the same public URL and session at V1.
    member = login(visitor, "/auth", "google")
    report = studio.get(b + "report").json()
    assert report["synthetic"] is True
    assert report["dailyVisitors"][-2:] == [120, 144]
    # Only the prepared report gets the additional demo metrics in Studio's example.ts.
    assert report["reportId"] == B["reportId"] and "cta" not in report
    assert B["cta"] == {"seen": 52, "clicked": 18}
    assert round(100 * B["cta"]["clicked"] / B["cta"]["seen"]) == 35
    proposal = studio.get(b + "reports/" + report["reportId"] + "/proposal").json()
    assert proposal["current"] == B["current"]
    expected = deepcopy(B["current"])
    expected["blocks"][0]["text"] = B["candidate"]["blocks"][0]["text"]
    assert proposal["candidate"] == expected != proposal["current"]
    check_public_b(visitor, "v1", B["current"], member)
    choice = {k: proposal[k] for k in ("proposalId", "candidateHash", "baseRelease")}
    assert publish(studio, B["siteId"], choice) == "v2"
    check_public_b(visitor, "v2", expected, member)
    print("M01-05 cross_access=403 visitors=120,144 fixture_clicks=18/52 v1_ok=10 v2_ok=10 session=kept")

    # M06. Resume A's original job, edit once with AI and then save manual changes.
    assert login(studio, "/v1/auth", "google")["siteId"] == A["siteId"]
    assert studio.get(b + "report").status_code == 403
    result = studio.get(job).json()
    assert result["status"] == "succeeded" and result["spec"] == A["spec"]
    change = {"revision": result["revision"], "spec": result["spec"], "request": "첫 번째 수정"}
    edited = studio.post(job + "/edits", json=change, headers={"Idempotency-Key": "edit"})
    assert edited.status_code == 202
    draft = studio.get(a + "draft").json()
    assert draft["jobId"] == edited.json()["jobId"]
    blocks = draft["spec"]["blocks"]
    assert blocks[0]["text"] == change["request"]
    blocks[0]["text"] = "직접 바꾼 제목"
    blocks.insert(1, blocks.pop(2))
    assert blocks[1]["type"] == "card" and blocks[2]["targetId"] == blocks[1]["id"]
    body = {k: draft[k] for k in ("jobId", "revision", "spec")}
    assert studio.post(a + "draft", json={**body, "version": draft["version"]}).status_code == 200
    assert visitor.get("/sites/founder-a").status_code == 404
    release = publish(studio, A["siteId"], body)
    live = visitor.get("/sites/founder-a").json()
    assert live["releaseId"] == release and live["spec"] == draft["spec"]
    assert visitor.get("/sites/founder-b").json()["spec"] == expected
    create_call.assert_called_once()
    edit_call.assert_called_once()
    print("M06 generated=1 ai_edits=1 manual_edits=2 publication=pending->live")
