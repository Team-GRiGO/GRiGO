from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from main import app

URL = "/v1/auth/withdrawal"
HEADERS = {"Origin": "http://127.0.0.1:3000", "Idempotency-Key": "test-1"}


def login(client, provider="google"):
    start = client.get(f"/v1/auth/{provider}/start")
    assert client.get(start.headers["location"]).status_code == 307


@pytest.fixture
def browser(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_MOCK_WITHDRAWAL", "1")
    with TestClient(app, follow_redirects=False) as client:
        yield client


def submit(client, headers=HEADERS):
    return client.post(URL, headers=headers, json={"confirm": True})


def test_withdrawal_mock_only(browser, monkeypatch):
    login(browser)
    monkeypatch.delenv("GRIGO_MOCK_WITHDRAWAL")
    assert submit(browser).status_code == 404
    monkeypatch.setenv("GRIGO_MOCK_WITHDRAWAL", "1")
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    assert submit(browser).status_code == 404


def test_withdrawal_requires_self_and_confirmation(browser):
    assert submit(browser).status_code == 401
    login(browser)
    for body in (
        {"confirm": False},
        {"confirm": 1},
        {"confirm": True, "userId": "other"},
    ):
        assert browser.post(URL, headers=HEADERS, json=body).status_code == 422
    assert (
        submit(browser, {**HEADERS, "Origin": "https://example.test"}).status_code
        == 403
    )
    assert browser.get("/v1/auth/me").json()["siteId"] == "founder-a"


def test_withdrawal_revokes_only_own_sessions_and_replays(browser):
    with (
        TestClient(app, follow_redirects=False) as second,
        TestClient(app, follow_redirects=False) as other,
    ):
        login(browser)
        login(second)
        login(other, "kakao")
        cookie = browser.cookies["grigo_founder"]
        before = datetime.now(UTC)
        result = submit(browser)
        assert result.status_code == 202
        assert result.json()["status"] == "mock_pending"
        scheduled = datetime.fromisoformat(result.json()["scheduledAt"])
        assert (
            before + timedelta(days=14)
            <= scheduled
            <= datetime.now(UTC) + timedelta(days=14)
        )
        assert "grigo_founder" not in browser.cookies
        assert (
            browser.get("/v1/auth/me").json() == second.get("/v1/auth/me").json() == {}
        )
        assert other.get("/v1/sites/founder-b/report").status_code == 200
        browser.cookies.set("grigo_founder", cookie, domain="testserver.local")
        changed = {**HEADERS, "Idempotency-Key": "different"}
        assert submit(browser, changed).status_code == 401
        assert submit(browser).json() == result.json()
        login(browser)
        assert submit(browser, changed).json() == result.json()
