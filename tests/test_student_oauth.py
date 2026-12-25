from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import runtime
from fastapi.testclient import TestClient

from packages import login, oauth


@pytest.fixture
def browser(monkeypatch, tmp_path):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_ENABLE_NAVER", "1")
    monkeypatch.setenv("GRIGO_RUNTIME_ORIGIN", "https://api.example.test")
    monkeypatch.setenv("GRIGO_PUBLIC_ORIGIN", "https://class.example.test")
    for name in ("KAKAO", "GOOGLE", "NAVER"):
        monkeypatch.setenv(name + "_CLIENT_ID", "client")
        monkeypatch.setenv(name + "_CLIENT_SECRET", "secret")
    with TestClient(
        runtime.app, base_url="https://api.example.test", follow_redirects=False
    ) as client:
        yield client


def start(browser, provider):
    response = browser.get(f"/auth/{provider}/start")
    assert response.status_code == 307
    assert "Secure" in response.headers["set-cookie"]
    location = urlsplit(response.headers["location"])
    params = parse_qs(location.query)
    if provider == "google":
        assert location.netloc == "accounts.google.com"
        assert params["scope"] == ["openid"]
    assert "secret" not in location.query
    assert params["redirect_uri"] == [
        f"https://api.example.test/auth/{provider}/callback"
    ]
    return params["state"][0]


@pytest.mark.parametrize("provider", ["kakao", "google", "naver"])
def test_oauth(browser, provider, monkeypatch):
    def provider_response(request):
        if request.method == "POST":
            assert request.url.host == {
                "kakao": "kauth.kakao.com",
                "google": "oauth2.googleapis.com",
                "naver": "nid.naver.com",
            }[provider]
            body = parse_qs(request.content.decode())
            assert body["client_secret"] == ["secret"]
            assert body["code"] == ["test-code"]
            if provider == "naver":
                assert body["state"] == [state]
            return httpx.Response(200, json={"access_token": "test-token"})
        assert request.headers["Authorization"] == "Bearer test-token"
        if provider == "kakao":
            assert request.url.path == "/v2/user/me"
            return httpx.Response(200, json={"id": 12})
        if provider == "google":
            assert str(request.url) == "https://openidconnect.googleapis.com/v1/userinfo"
            return httpx.Response(200, json={"sub": "12"})
        assert request.url.path == "/v1/nid/me"
        return httpx.Response(200, json={"resultcode": "00", "response": {"id": "12"}})

    client = httpx.Client
    monkeypatch.setattr(
        oauth.httpx,
        "Client",
        lambda **kw: client(transport=httpx.MockTransport(provider_response), **kw),
    )
    callback = f"/auth/{provider}/callback"
    previous = None
    for _ in range(2):
        state = start(browser, provider)
        params = {"code": "test-code", "state": state}
        result = browser.get(callback, params=params)
        assert (
            result.headers["location"] == "https://class.example.test/?site=founder-b"
        )
        assert "Secure" in result.headers["set-cookie"]
        assert browser.get(callback, params=params).status_code == 400
        member = browser.get("/auth/me").json()
        assert member["provider"] == provider and member["siteId"] == "founder-b"
        assert member["memberId"] != "12"
        if previous:
            assert member == previous
        previous = member
        browser.post("/auth/logout")
        assert browser.get("/auth/me").json() == {}


def test_state_and_cancel(browser, monkeypatch):
    state = start(browser, "kakao")
    params = {"state": state, "error": "access_denied"}
    with TestClient(runtime.app, base_url="https://api.example.test") as other:
        assert other.get("/auth/kakao/callback", params=params).status_code == 400
    assert browser.get("/auth/naver/callback", params=params).status_code == 400
    assert (
        browser.get("/auth/kakao/callback", params=params)
        .headers["location"]
        .endswith("&denied=1")
    )
    assert browser.get("/auth/me").json() == {}
    state = start(browser, "naver")
    now = login.time()
    monkeypatch.setattr(login, "time", lambda: now + login.STATE_TTL)
    assert (
        browser.get(
            "/auth/naver/callback", params={"state": state, "code": "test"}
        ).status_code
        == 400
    )


def test_naver_disabled_for_mvp(browser, monkeypatch):
    monkeypatch.delenv("GRIGO_ENABLE_NAVER")
    assert browser.get("/auth/naver/start").status_code == 404
    assert (
        browser.get("/auth/naver/callback", params={"state": "test"}).status_code == 404
    )
    assert start(browser, "kakao")
    assert start(browser, "google")


def test_missing_credentials_and_provider_error(browser, monkeypatch):
    monkeypatch.delenv("NAVER_CLIENT_SECRET")
    assert browser.get("/auth/naver/start").status_code == 503
    state = start(browser, "kakao")
    monkeypatch.setattr(
        httpx.Client,
        "post",
        lambda *args, **kwargs: httpx.Response(
            200,
            json={"error": "bad_code"},
            request=httpx.Request("POST", "https://example.test"),
        ),
    )
    response = browser.get(
        "/auth/kakao/callback", params={"state": state, "code": "test"}
    )
    assert response.status_code == 502
    assert "bad_code" not in response.text
    assert browser.get("/auth/me").json() == {}
