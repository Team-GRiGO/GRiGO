from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime


def test_page_ownership_and_publication(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_AI_MODE", "mock")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    root = "/v1/sites/founder-b/pages"
    b = {"Authorization": "Bearer dev-b", "Idempotency-Key": "create"}
    a = {"Authorization": "Bearer dev-a"}
    with TestClient(app) as client, TestClient(runtime) as public:
        created = client.post(root, headers=b, json={"name": "여름 특강"})
        assert created.status_code == 201
        assert created.json()["preview"] is None
        assert client.post(root, headers=b, json={"name": "여름 특강"}).json() == created.json()
        assert client.post(root, headers=b, json={"name": "다른 이름"}).status_code == 409
        site = created.json()["siteId"]
        path = f"/v1/sites/{site}"
        assert client.get(path + "/publication", headers=a).status_code == 403
        assert client.get(path + "/pages", headers=b).status_code == 403
        assert client.get("/v1/sites/founder-b-unknown/releases", headers=b).status_code == 403
        assert client.get("/v1/sites/founder-a/pages", headers=a).json()[0]["siteId"] == "founder-a"
        assert public.get("/sites/" + site).status_code == 404
        job = client.post(path + "/generations", headers=b, json={"prompt": "여름 특강 소개"})
        assert job.status_code == 202
        draft = client.get(path + "/draft", headers=b).json()
        payload = {key: draft[key] for key in ("jobId", "revision", "spec")}
        assert client.post(path + "/releases", headers=b, json=payload).status_code == 202
        pages = client.get(root, headers=b).json()
        assert [p["siteId"] for p in pages] == ["founder-b", site]
        assert pages[1]["status"] == "live"
        assert pages[1]["preview"] == draft["spec"]
        assert pages[1]["updatedAt"]
        assert public.get("/sites/" + site).json()["spec"] == draft["spec"]
        assert client.post(path + "/unpublish", headers=b).status_code == 200
        closed = client.get(root, headers=b).json()[1]
        assert closed["status"] == "unpublished"
        assert closed["reopenUntil"]
        assert public.get("/sites/" + site).status_code == 503
        assert client.post(path + "/reopen", headers={**b, "Idempotency-Key": "reopen"}).status_code == 200
        assert public.get("/sites/" + site).status_code == 200
