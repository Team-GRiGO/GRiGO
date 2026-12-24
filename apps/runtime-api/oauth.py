"""B student OAuth. Provider credentials and tokens stay on the runtime API."""

import os
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import HTTPException


def real_login():
    mode = os.getenv("GRIGO_AUTH_MODE", "mock")
    if mode not in ("mock", "oauth"):
        raise HTTPException(503, "Invalid login mode")
    return mode == "oauth"


def origin(name):
    value = os.getenv(name, "").rstrip("/")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise HTTPException(503, "Invalid login origin") from None
    if (
        parsed.scheme != "https"
        or port == 0
        or not parsed.hostname
        or parsed.username is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise HTTPException(503, "HTTPS login origin required")
    return value


def credentials(provider):
    client_id = os.getenv(f"{provider.upper()}_CLIENT_ID")
    secret = os.getenv(f"{provider.upper()}_CLIENT_SECRET")
    if not client_id or not secret:
        raise HTTPException(503, "Login provider is not configured")
    return client_id, secret


def callback_url(provider):
    return origin("GRIGO_RUNTIME_ORIGIN") + f"/auth/{provider}/callback"


def authorize(provider, state):
    client_id, _ = credentials(provider)
    endpoints = {
        "kakao": "https://kauth.kakao.com/oauth/authorize",
        "google": "https://accounts.google.com/o/oauth2/v2/auth",
        "naver": "https://nid.naver.com/oauth2.0/authorize",
    }
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": callback_url(provider),
        "state": state,
    }
    if provider == "google":
        params["scope"] = "openid"
    return endpoints[provider] + "?" + urlencode(params)


def member_id(provider, code, state):
    client_id, secret = credentials(provider)
    params = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "client_secret": secret,
        "code": code,
        "redirect_uri": callback_url(provider),
    }
    if provider == "kakao":
        token_url = "https://kauth.kakao.com/oauth/token"
        profile_url = "https://kapi.kakao.com/v2/user/me"
    elif provider == "google":
        token_url = "https://oauth2.googleapis.com/token"
        profile_url = "https://openidconnect.googleapis.com/v1/userinfo"
    else:
        token_url = "https://nid.naver.com/oauth2.0/token"
        profile_url = "https://openapi.naver.com/v1/nid/me"
        params["state"] = state
    try:
        with httpx.Client(timeout=5, follow_redirects=False) as client:
            token = client.post(token_url, data=params).raise_for_status().json()
            access = token["access_token"]
            if not isinstance(access, str) or not access or token.get("error"):
                raise ValueError()
            profile = (
                client.get(profile_url, headers={"Authorization": "Bearer " + access})
                .raise_for_status()
                .json()
            )
            if provider == "naver":
                if profile["resultcode"] != "00":
                    raise ValueError()
                identity = profile["response"]["id"]
            elif provider == "google":
                identity = profile["sub"]
                if not isinstance(identity, str):
                    raise ValueError()
            else:
                identity = profile["id"]
            if type(identity) not in (str, int) or not str(identity).strip():
                raise ValueError()
            return str(identity)
    except (httpx.HTTPError, KeyError, ValueError, TypeError, UnicodeError):
        raise HTTPException(502, "Login provider request failed") from None
