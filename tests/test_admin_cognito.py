import base64
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from main import app

from packages import admin_cognito, login

API = "/v1/admin/"
COGNITO = "https://example-operator-test.auth.ap-northeast-2.amazoncognito.com"
SUB = "designated-operator"


def test_managed_operator_login(monkeypatch, tmp_path):
    settings = {
        "GRIGO_DATA": str(tmp_path),
        "GRIGO_ADMIN_AUTH_MODE": "cognito",
        "GRIGO_ADMIN_COGNITO_POOL_ID": "ap-northeast-2_ops",
        "GRIGO_ADMIN_COGNITO_CLIENT_ID": "operator-client",
        "GRIGO_ADMIN_COGNITO_SUB": SUB,
        "GRIGO_CONTROL_ORIGIN": "https://control.example",
        "GRIGO_STUDIO_ORIGIN": "https://studio.example",
    }
    for key, value in settings.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(admin_cognito, "checked_domain", lambda *args: COGNITO)
    original_clock = admin_cognito.time()
    clock = [original_clock]
    monkeypatch.setattr(admin_cognito, "time", lambda: clock[0])
    monkeypatch.setattr(login, "time", lambda: clock[0])
    with TestClient(app, base_url="https://control.example", follow_redirects=False) as browser:
        assert browser.post(API + "login", json={"id": "ops", "password": "old"}).status_code == 401
        assert browser.get(API + "overview").status_code == 401

        def start():
            response = browser.get(API + "cognito/start")
            query = parse_qs(urlsplit(response.headers["location"]).query)
            assert query["prompt"] == ["login"]
            assert query["acr_values"] == [admin_cognito.TOTP_LEVEL]
            assert query["code_challenge_method"] == ["S256"]
            return query["state"][0]

        def callback(state, **params):
            return browser.get(API + "cognito/callback", params={"state": state, **params})

        def token(url, *, data, timeout):
            assert url == COGNITO + "/oauth2/token"
            assert data["code"] == "approved-code"
            assert data["code_verifier"]
            payload = base64.urlsafe_b64encode(json.dumps({
                "iss": "https://cognito-idp.ap-northeast-2.amazonaws.com/ap-northeast-2_ops",
                "aud": "operator-client", "token_use": "id", "sub": token_subject[0],
                "auth_time": int(clock[0]) + auth_offset[0], "acr": admin_cognito.TOTP_LEVEL, "amr": methods,
            }).encode()).decode()
            return httpx.Response(200, json={
                "access_token": "fixture-token", "id_token": "header." + payload + ".fixture",
            }, request=httpx.Request("POST", url))

        def user_info(url, *, headers, timeout):
            assert url == COGNITO + "/oauth2/userInfo"
            assert headers["Authorization"] == "Bearer fixture-token"
            return httpx.Response(200, json={"sub": subject[0]}, request=httpx.Request("GET", url))

        monkeypatch.setattr(admin_cognito.httpx, "post", token)
        monkeypatch.setattr(admin_cognito.httpx, "get", user_info)
        subject = ["other-user"]
        token_subject = ["other-user"]
        methods = ["pwd", "otp", "mfa"]
        auth_offset = [0]
        assert callback(start(), error="access_denied").headers["location"].endswith("login=failed")
        assert callback(start(), code="approved-code").headers["location"].endswith("login=denied")
        assert browser.get(API + "me").status_code == 401
        subject[0] = SUB
        assert callback(start(), code="approved-code").headers["location"].endswith("login=denied")
        token_subject[0] = SUB
        subject[0] = "other-user"
        assert callback(start(), code="approved-code").headers["location"].endswith("login=denied")
        subject[0] = SUB
        state = start()

        def unavailable(*args):
            raise HTTPException(503, "Operator login unavailable")

        with monkeypatch.context() as outage:
            outage.setattr(admin_cognito, "checked_domain", unavailable)
            response = callback(state, code="approved-code")
            assert response.headers["location"].endswith("login=failed")
            assert admin_cognito.FLOW_COOKIE not in browser.cookies
        assert callback(state, code="approved-code").headers["location"].endswith("login=failed")
        methods.remove("otp")
        assert callback(start(), code="approved-code").headers["location"].endswith("login=failed")
        methods.append("otp")
        auth_offset[0] = -1
        assert callback(start(), code="approved-code").headers["location"].endswith("login=failed")
        auth_offset[0] = 0
        state = start()
        with TestClient(app, base_url="https://control.example", follow_redirects=False) as other:
            assert other.get(API + "cognito/callback", params={"state": state, "code": "approved-code"}).headers["location"].endswith("login=failed")
        assert callback(state, code="approved-code").headers["location"] == "https://studio.example/admin"
        assert browser.get(API + "me").json() == {"userId": SUB, "role": "admin"}
        assert callback(state, code="approved-code").headers["location"].endswith("login=failed")
        with TestClient(app, base_url="https://control.example", follow_redirects=False) as other:
            other_start = other.get(API + "cognito/start")
            other_state = parse_qs(urlsplit(other_start.headers["location"]).query)["state"][0]
            other.get(API + "cognito/callback", params={"state": other_state, "code": "approved-code"})
            assert other.get(API + "me").status_code == 200
            assert other.post(API + "logout").status_code == 200
            assert other.get(API + "me").status_code == 401
            assert browser.get(API + "me").status_code == 200
        clock[0] += 1799
        assert browser.get(API + "me", headers={"X-GRIGO-Background": "1"}).status_code == 200
        clock[0] += 1
        assert browser.get(API + "me").status_code == 401
        assert callback(start(), code="approved-code").status_code == 307
        monkeypatch.setenv("GRIGO_ADMIN_SESSION_GENERATION", "2")
        assert browser.get(API + "me").status_code == 401

        assert callback(start(), code="approved-code").status_code == 307
        for _ in range(16):
            clock[0] += 1799
            assert browser.get(API + "me").status_code == 200
        clock[0] += 16
        assert browser.get(API + "me").status_code == 401


def test_policy_cache_expires_and_keys_by_callback(monkeypatch):
    clock = [0]
    calls = []

    def check(pool, client, callback):
        calls.append((pool, client, callback))
        if clock[0] == 60:
            raise HTTPException(503, "Operator login unavailable")
        return COGNITO

    monkeypatch.setattr(admin_cognito, "_policy_cache", None)
    monkeypatch.setattr(admin_cognito, "monotonic", lambda: clock[0])
    monkeypatch.setattr(admin_cognito, "check_policy", check)
    keys = ("ap-northeast-2_ops", "operator-client")
    assert admin_cognito.checked_domain(*keys, "/old") == COGNITO
    assert admin_cognito.checked_domain(*keys, "/new") == COGNITO
    clock[0] = 59
    assert admin_cognito.checked_domain(*keys, "/new") == COGNITO
    assert len(calls) == 2
    clock[0] = 60
    with pytest.raises(HTTPException, match="503"):
        admin_cognito.checked_domain(*keys, "/new")
    clock[0] = 64
    with pytest.raises(HTTPException, match="503"):
        admin_cognito.checked_domain(*keys, "/new")
    assert len(calls) == 3
    clock[0] = 65
    assert admin_cognito.checked_domain(*keys, "/new") == COGNITO
    assert len(calls) == 4
    with admin_cognito._policy_lock:
        with pytest.raises(HTTPException, match="503"):
            admin_cognito.checked_domain(*keys, "/new")
    assert len(calls) == 4
