from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime

from packages import oauth


@pytest.mark.parametrize("provider", ["google", "kakao"])
def test_founder_profile_and_logout(tmp_path, monkeypatch, provider):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_CONTROL_ORIGIN", "https://control.example.test")
    monkeypatch.setenv("GRIGO_STUDIO_ORIGIN", "https://studio.example.test")
    monkeypatch.setenv(provider.upper() + "_CLIENT_ID", "test")
    monkeypatch.setenv(provider.upper() + "_CLIENT_SECRET", "secret")
    callback = f"/v1/auth/{provider}/callback"
    photo = "https://example.test/photo"

    def respond(request):
        if request.method == "POST":
            assert parse_qs(request.content.decode())["redirect_uri"] == [
                "https://control.example.test" + callback
            ]
            return httpx.Response(200, json={"access_token": "fake"})
        if provider == "google":
            return httpx.Response(
                200, json={"sub": "123", "name": "Alice", "picture": photo}
            )
        return httpx.Response(
            200, json={"id": 123, "kakao_account": {"profile": {"nickname": "Alice"}}}
        )

    client = httpx.Client
    with TestClient(
        app, base_url="https://control.example.test", follow_redirects=False
    ) as browser:
        monkeypatch.setattr(
            oauth.httpx,
            "Client",
            lambda **kw: client(transport=httpx.MockTransport(respond), **kw),
        )
        start = browser.get(f"/v1/auth/{provider}/start")
        query = parse_qs(urlsplit(start.headers["location"]).query)
        if provider == "google":
            assert query["scope"] == ["openid profile"]
        params = {"state": query["state"][0], "code": "code"}
        result = browser.get(callback, params=params)
        assert result.headers["location"] == "https://studio.example.test/"
        assert browser.get(callback, params=params).status_code == 400
        profile = browser.get("/v1/auth/me").json()
        assert profile["userId"] and profile["userId"] != "123"
        assert profile["name"] == "Alice"
        assert "email" not in profile
        assert profile["siteId"] is None
        a = "/v1/sites/founder-a/releases"
        b = "/v1/sites/founder-b/releases"
        assert browser.get(a).status_code == 403
        slot = "A" if provider == "google" else "B"
        own, other = (a, b) if slot == "A" else (b, a)
        monkeypatch.setenv(f"GRIGO_FOUNDER_{slot}_USER_ID", profile["userId"])
        assert browser.get(own).status_code == 200
        assert browser.get(other).status_code == 403
        assert browser.get("/v1/auth/me").json()["siteId"] == "founder-" + slot.lower()
        assert (
            browser.get(
                own, headers={"Authorization": "Bearer dev-" + slot.lower()}
            ).status_code
            == 403
        )
        if slot == "B":
            assert browser.get("/v1/sites/founder-b/report").status_code == 200
        else:
            monkeypatch.setenv("GRIGO_DELAY", "0")
            created = browser.post(
                "/v1/sites/founder-a/generations",
                json={"prompt": "Create a course landing page"},
                headers={"Idempotency-Key": "founder"},
            )
            assert created.status_code == 202
        monkeypatch.setenv("GRIGO_FOUNDER_B_USER_ID", profile["userId"])
        monkeypatch.setenv("GRIGO_FOUNDER_A_USER_ID", profile["userId"])
        assert browser.get(own).status_code == 403
        assert profile["profileImageUrl"] == (photo if provider == "google" else None)
        assert (
            browser.get(
                "/v1/sites/founder-b/report", headers={"Authorization": "Bearer dev-b"}
            ).status_code
            == 403
        )
        assert browser.post("/v1/auth/logout").json() == {"ok": True}
        assert browser.get("/v1/auth/me").json() == {}
        assert browser.get(own).status_code == 401
        assert (
            browser.get(own, headers={"Authorization": "Bearer dev-a"}).status_code
            == 401
        )


def test_founder_mock_isolated_from_student(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")
    monkeypatch.setenv("GRIGO_AUTH_MODE", "mock")
    with (
        TestClient(app, follow_redirects=False) as studio,
        TestClient(runtime, follow_redirects=False) as student,
    ):
        start = studio.get("/v1/auth/google/start")
        assert studio.get(start.headers["location"]).status_code == 307
        assert studio.get("/v1/auth/me").json()["provider"] == "google"
        student.cookies.set("grigo_student", studio.cookies["grigo_founder"])
        assert student.get("/auth/me").json() == {}
        studio.post("/v1/auth/logout")
        denied = studio.get("/v1/auth/kakao/start?deny=true")
        assert "denied=1" in studio.get(denied.headers["location"]).headers["location"]
        assert studio.get("/v1/auth/me").json() == {}
