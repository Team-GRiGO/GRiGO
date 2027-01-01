import base64
import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from main import app
from test_admin import (
    ACCOUNTS,
    COGNITO_SETTINGS,
    assert_operator_required,
    control,
    enter,
)

from packages import admin_cognito, admin_login, login

API = "/v1/admin/"
COGNITO = "https://example-operator-test.auth.ap-northeast-2.amazoncognito.com"
SUB = COGNITO_SETTINGS["GRIGO_ADMIN_COGNITO_SUB"]


def assert_operator_access(browser, stage):
    for path in ("me", "overview", "tasks", "controls"):
        response = browser.get(API + path)
        assert response.status_code == 200, f"{stage}: GET {API}{path}"
        if path == "me":
            assert response.json() == {"userId": SUB, "role": "admin"}
    response = control(browser, "ai", False, stage)
    assert response.status_code == 200, f"{stage}: POST {API}controls"


def test_managed_operator_login(monkeypatch, tmp_path):
    settings = {
        **COGNITO_SETTINGS,
        "GRIGO_DATA": str(tmp_path),
        "GRIGO_ADMIN_ACCOUNTS": ", ".join(ACCOUNTS),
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
        with monkeypatch.context() as local:
            local.delenv("GRIGO_ADMIN_AUTH_MODE")
            assert enter(browser).json() == {"userId": "ops", "role": "admin"}
            assert browser.get(API + "me").status_code == 200
        assert_operator_required(browser, "existing local operator session")
        browser.cookies.clear()
        assert enter(browser).status_code == 401
        assert_operator_required(browser, "disabled local login")

        def start(client=browser):
            response = client.get(API + "cognito/start")
            query = parse_qs(urlsplit(response.headers["location"]).query)
            assert query["prompt"] == ["login"]
            assert query["acr_values"] == [admin_cognito.TOTP_LEVEL]
            assert query["code_challenge_method"] == ["S256"]
            return query["state"][0]

        def callback(state, *, client=browser, **params):
            return client.get(API + "cognito/callback", params={"state": state, **params})

        def sign_in(client=browser):
            response = callback(start(client), client=client, code="approved-code")
            assert response.headers["location"] == "https://studio.example/admin"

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
        assert_operator_required(browser, "wrong operator")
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
        assert_operator_required(browser, "incomplete MFA")
        methods.append("otp")
        auth_offset[0] = -1
        assert callback(start(), code="approved-code").headers["location"].endswith("login=failed")
        auth_offset[0] = 0
        state = start()
        with TestClient(app, base_url="https://control.example", follow_redirects=False) as other:
            assert other.get(API + "cognito/callback", params={"state": state, "code": "approved-code"}).headers["location"].endswith("login=failed")
        assert callback(state, code="approved-code").headers["location"] == "https://studio.example/admin"
        assert_operator_access(browser, "designated operator")
        assert callback(state, code="approved-code").headers["location"].endswith("login=failed")
        with TestClient(app, base_url="https://control.example", follow_redirects=False) as other:
            sign_in(other)
            assert other.get(API + "me").status_code == 200
            saved = other.cookies[admin_login.COOKIE]
            with login.login_store() as conn:
                row = conn.execute(
                    "SELECT value, expires FROM logins WHERE kind='cognito-mfa' AND id=?",
                    (login.digest(saved),),
                ).fetchone()
            assert row == (str(int(clock[0])), int(clock[0]) + 300)
            assert other.post(API + "logout").status_code == 200
            assert admin_cognito.mfa_expiry(saved) is None
            assert_operator_required(other, "logged-out operator")
            other.headers["Cookie"] = f"{admin_login.COOKIE}={saved}"
            assert_operator_required(other, "replayed logged-out operator cookie")
            del other.headers["Cookie"]
            sign_in(other)
            assert_operator_access(other, "reauthentication after logout")
            assert browser.get(API + "me").status_code == 200
        clock[0] += 1799
        assert browser.get(API + "me", headers={"X-GRIGO-Background": "1"}).status_code == 200
        clock[0] += 1
        assert_operator_required(browser, "30-minute idle expiry")
        sign_in()
        assert_operator_access(browser, "reauthentication after idle expiry")
        monkeypatch.setenv("GRIGO_ADMIN_SESSION_GENERATION", "2")
        assert_operator_required(browser, "revoked operator generation")

        sign_in()
        assert_operator_access(browser, "reauthentication after revocation")
        for _ in range(16):
            clock[0] += 1799
            assert browser.get(API + "me").status_code == 200
        clock[0] += 16
        assert_operator_required(browser, "eight-hour absolute expiry")
        sign_in()
        assert_operator_access(browser, "reauthentication after absolute expiry")


def test_policy_requires_admin_registration_and_authenticator_mfa(monkeypatch):
    pool = COGNITO_SETTINGS["GRIGO_ADMIN_COGNITO_POOL_ID"]
    client = COGNITO_SETTINGS["GRIGO_ADMIN_COGNITO_CLIENT_ID"]
    callback = "https://control.example" + API + "cognito/callback"
    registration = {"AllowAdminCreateUserOnly": True}
    software_token = {"Enabled": True}
    mfa = {"MfaConfiguration": "ON", "SoftwareTokenMfaConfiguration": software_token}
    cognito = Mock()
    monkeypatch.setattr(admin_cognito.boto3, "client", Mock(return_value=cognito))
    cognito.get_user_pool_mfa_config.return_value = mfa
    cognito.describe_user_pool.return_value = {"UserPool": {
        "Domain": "example-operator-test", "AdminCreateUserConfig": registration,
    }}
    cognito.describe_user_pool_domain.return_value = {"DomainDescription": {
        "UserPoolId": pool, "ManagedLoginVersion": 2, "Status": "ACTIVE",
    }}
    cognito.describe_user_pool_client.return_value = {"UserPoolClient": {
        "SupportedIdentityProviders": ["COGNITO"],
        "AllowedOAuthFlowsUserPoolClient": True,
        "AllowedOAuthFlows": ["code"],
        "AllowedOAuthScopes": ["openid"],
        "CallbackURLs": [callback],
    }}
    assert admin_cognito.check_policy(pool, client, callback) == COGNITO
    for policy, key, value in (
        (registration, "AllowAdminCreateUserOnly", False),
        (mfa, "MfaConfiguration", "OPTIONAL"),
        (software_token, "Enabled", False),
        (mfa, "SmsMfaConfiguration", {"SnsCallerArn": "fixture-role"}),
    ):
        with monkeypatch.context() as changed:
            changed.setitem(policy, key, value)
            with pytest.raises(HTTPException) as failure:
                admin_cognito.check_policy(pool, client, callback)
            assert failure.value.status_code == 503, key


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
    with admin_cognito._policy_lock, pytest.raises(HTTPException, match="503"):
        admin_cognito.checked_domain(*keys, "/new")
    assert len(calls) == 4
