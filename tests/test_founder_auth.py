from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime

from packages import oauth


@pytest.mark.parametrize("provider", ["google", "kakao", "naver"])
def test_founder_profile_and_logout(tmp_path, monkeypatch, provider):
    monkeypatch.setenv("GRIGO_ENABLE_NAVER", "1")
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
            if provider == "naver":
                assert parse_qs(request.content.decode())["state"] == query["state"]
            assert parse_qs(request.content.decode())["redirect_uri"] == [
                "https://control.example.test" + callback
            ]
            return httpx.Response(200, json={"access_token": "fake"})
        if provider == "naver":
            assert request.url.host == "openapi.naver.com"
            return httpx.Response(
                200,
                json={
                    "resultcode": "00",
                    "response": {
                        "id": "123",
                        "nickname": "Alice",
                        "profile_image": photo,
                    },
                },
            )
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
        assert (
            browser.get(f"/v1/auth/{provider}/start?mock_site=founder-a").status_code
            == 400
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
        assert profile["provider"] == provider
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
        uid = profile["userId"]
        monkeypatch.setenv("GRIGO_MOCK_FOUNDER_SITE", "founder-b")
        monkeypatch.setenv(f"GRIGO_FOUNDER_{slot}_USER_ID", f"{uid}0, ,")
        assert browser.get(own).status_code == 403
        monkeypatch.setenv(f"GRIGO_FOUNDER_{slot}_USER_ID", f"another, {uid}, {uid},")
        assert browser.get(own).status_code == 200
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
        monkeypatch.setenv("GRIGO_FOUNDER_B_USER_ID", f"other-b,{uid}")
        monkeypatch.setenv("GRIGO_FOUNDER_A_USER_ID", f"{uid},other-a")
        assert browser.get("/v1/auth/me").json()["siteId"] is None
        assert browser.get(own).status_code == 403
        assert profile["profileImageUrl"] == (photo if provider != "kakao" else None)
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


def test_two_oauth_accounts_share_one_site(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_STUDIO_ORIGIN", "https://studio.example.test")
    monkeypatch.setattr(
        oauth, "authorize", lambda provider, state, founder: f"/?state={state}"
    )
    monkeypatch.setattr(oauth, "exchange", lambda *args: ("123", "Alice", None))
    with (
        TestClient(
            app, base_url="https://control.example.test", follow_redirects=False
        ) as google,
        TestClient(
            app, base_url="https://control.example.test", follow_redirects=False
        ) as kakao,
    ):
        ids = []
        for provider, browser in (("google", google), ("kakao", kakao)):
            start = browser.get(f"/v1/auth/{provider}/start")
            state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
            browser.get(
                f"/v1/auth/{provider}/callback", params={"state": state, "code": "test"}
            )
            ids.append(browser.get("/v1/auth/me").json()["userId"])
        assert ids[0] != ids[1]
        for slot in ("A", "B"):
            setting = f"GRIGO_FOUNDER_{slot}_USER_ID"
            monkeypatch.setenv(setting, ",".join(ids))
            site = "founder-" + slot.lower()
            for browser in (google, kakao):
                assert browser.get("/v1/auth/me").json()["siteId"] == site
                assert browser.get(f"/v1/sites/{site}/releases").status_code == 200
            monkeypatch.delenv(setting)


@pytest.mark.parametrize("provider", ["google", "kakao", "naver"])
def test_founder_mock_site_selection(tmp_path, monkeypatch, provider):
    monkeypatch.setenv("GRIGO_ENABLE_NAVER", "1")
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    with TestClient(app, follow_redirects=False) as browser:
        for site, other in (("founder-a", "founder-b"), ("founder-b", "founder-a")):
            start = browser.get(f"/v1/auth/{provider}/start?mock_site={site}")
            callback = start.headers["location"]
            assert browser.get(callback.replace(site, other)).status_code == 400
            assert browser.get(callback).status_code == 307
            assert browser.get("/v1/auth/me").json()["siteId"] == site
            assert browser.get(f"/v1/sites/{site}/releases").status_code == 200
            assert browser.get(f"/v1/sites/{other}/releases").status_code == 403
        assert (
            browser.get(f"/v1/auth/{provider}/start?mock_site=unknown").status_code
            == 422
        )


def test_founder_mock_independent_browsers(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_MOCK_FOUNDER_SITE", "founder-a")
    with (
        TestClient(app, follow_redirects=False) as a,
        TestClient(app, follow_redirects=False) as b,
    ):
        for client, provider in ((a, "google"), (b, "kakao")):
            start = client.get(f"/v1/auth/{provider}/start")
            assert client.get(start.headers["location"]).status_code == 307
        assert a.get("/v1/auth/me").json()["siteId"] == "founder-a"
        assert b.get("/v1/auth/me").json()["siteId"] == "founder-b"
        assert a.get("/v1/sites/founder-a/releases").status_code == 200
        assert b.get("/v1/sites/founder-b/report").status_code == 200
        assert a.get("/v1/sites/founder-b/report").status_code == 403
        assert b.get("/v1/sites/founder-a/releases").status_code == 403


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
        student.cookies.set("grigo_student_founder-b", studio.cookies["grigo_founder"])
        assert student.get("/auth/me").json() == {}
        studio.post("/v1/auth/logout")
        denied = studio.get("/v1/auth/kakao/start?deny=true")
        assert "denied=1" in studio.get(denied.headers["location"]).headers["location"]
        assert studio.get("/v1/auth/me").json() == {}


def test_naver_founder_opt_in(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.delenv("GRIGO_ENABLE_NAVER", raising=False)
    with TestClient(app, follow_redirects=False) as client:
        start = "/v1/auth/naver/start"
        assert client.get(start).status_code == 404
        assert client.get("/v1/auth/naver/callback?state=test").status_code == 404
        monkeypatch.setenv("GRIGO_ENABLE_NAVER", "1")
        assert client.get(client.get(start).headers["location"]).status_code == 307
        profile = client.get("/v1/auth/me").json()
        assert (profile["provider"], profile["siteId"]) == ("naver", "founder-a")
        monkeypatch.delenv("GRIGO_ENABLE_NAVER")
        assert client.get("/v1/auth/me").json() == {}
        assert client.get("/v1/sites/founder-a/releases").status_code == 401


@pytest.mark.parametrize("founder", [True, False])
def test_browser_callback_failure_returns_to_login(tmp_path, monkeypatch, founder, caplog):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    for mode in ("GRIGO_FOUNDER_AUTH_MODE", "GRIGO_AUTH_MODE"):
        monkeypatch.setenv(mode, "oauth")
    for name in ("CONTROL", "STUDIO", "RUNTIME", "PUBLIC"):
        monkeypatch.setenv(
            "GRIGO_" + name + "_ORIGIN", "https://" + name.lower() + ".test"
        )
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test")
    prefix = "/v1/auth" if founder else "/auth"
    target = (
        "https://studio.test/?loginError=1#login"
        if founder
        else "https://public.test/?site=founder-b&loginError=1"
    )
    with TestClient(
        app if founder else runtime,
        base_url="https://api.test",
        follow_redirects=False,
        headers={"Accept": "text/html"},
    ) as browser:

        def start():
            url = browser.get(prefix + "/google/start").headers["location"]
            return parse_qs(urlsplit(url).query)["state"][0]

        calls = []

        def unavailable(req):
            calls.append(req.method)
            return httpx.Response(503)

        client = httpx.Client
        monkeypatch.setattr(
            oauth.httpx,
            "Client",
            lambda **kw: client(transport=httpx.MockTransport(unavailable), **kw),
        )
        old, latest = start(), start()
        for state in (old, latest, latest):
            res = browser.get(
                prefix + "/google/callback", params={"state": state, "code": "private-code"}
            )
            assert res.status_code == 307
            assert res.headers["location"] == target
            assert res.headers["referrer-policy"] == "no-referrer"
            assert browser.get(prefix + "/me").json() == {}
        assert calls == ["POST"]
        res = browser.get(
            prefix + "/google/callback",
            params={"state": start(), "error": "server_error"},
        )
        assert res.headers["location"] == target
        messages = [r.getMessage() for r in caplog.records if r.name == "packages.login"]
        assert messages == [
            f"LOGIN_FAILED founder={founder} provider=google status={status} reason={reason}"
            for status, reason in [
                (400, "invalid_state"),
                (502, "exchange_failed"),
                (400, "invalid_state"),
                (400, "incomplete"),
            ]
        ]
