from fastapi.testclient import TestClient

from main import app


def test_daily_limit_counts_new_requests_but_not_idempotent_retries(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    path = "/v1/sites/founder-a/generations"
    client = TestClient(app)

    def post(key, prompt="test"):
        return client.post(path, json={"prompt": prompt}, headers={
            "Authorization": "Bearer dev-a", "Idempotency-Key": key,
        })

    first = post("first")
    retry = post("first")
    assert first.status_code == retry.status_code == 202
    assert first.json()["jobId"] == retry.json()["jobId"]
    assert post("first", "different").status_code == 409
    assert post("second").status_code == 429


def test_invalid_limit_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "bad")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    response = TestClient(app).post(
        "/v1/sites/founder-a/generations", json={"prompt": "test"},
        headers={"Authorization": "Bearer dev-a", "Idempotency-Key": "key"},
    )
    assert response.status_code == 503


def test_edits_share_the_generation_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    client = TestClient(app)
    base = "/v1/sites/founder-a/generations"
    headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": "create"}
    created = client.post(base, json={"prompt": "test"}, headers=headers)
    job = client.get(base + "/" + created.json()["jobId"], headers=headers).json()
    headers["Idempotency-Key"] = "edit"
    response = client.post(base + "/" + job["jobId"] + "/edits", headers=headers,
                           json={"revision": job["revision"], "spec": job["spec"], "request": "change"})
    assert response.status_code == 429
