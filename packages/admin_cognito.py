"""Managed Cognito login for the dedicated operations user pool."""

import base64
import binascii
import json
import logging
from hashlib import sha256
from os import getenv
from secrets import token_urlsafe
from threading import Lock
from time import monotonic, time
from urllib.parse import urlencode

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse

from packages.login import SESSION_TTL, digest, login_store
from packages.oauth import origin

FLOW_COOKIE = "grigo_admin_flow"
FLOW_PATH = "/v1/admin/cognito"
FLOW_TTL = 600
IDLE_TTL = 1800
POLICY_TTL = 60
POLICY_FAILURE_TTL = 5
POLICY_LOCK_TIMEOUT = 0.25
TOTP_LEVEL = "urn:cognito:loa:4"
SESSION_KIND = "cognito-session"
# Kept apart from the session, whose value older code must still read.
MFA_KIND = "cognito-mfa"
MFA_TTL = 300
LOG = logging.getLogger(__name__)
_policy_lock = Lock()
_policy_cache = None


def enabled():
    return getenv("GRIGO_ADMIN_AUTH_MODE") == "cognito"


def config():
    if not enabled():
        raise HTTPException(404, "Operator login unavailable")
    pool = getenv("GRIGO_ADMIN_COGNITO_POOL_ID", "")
    client = getenv("GRIGO_ADMIN_COGNITO_CLIENT_ID", "")
    subject = getenv("GRIGO_ADMIN_COGNITO_SUB", "")
    if not all((pool, client, subject)) or "_" not in pool:
        raise HTTPException(503, "Operator login unavailable")
    return pool, client, subject


def checked_domain(pool, client_id, callback):
    global _policy_cache
    key = (pool, client_id, callback)
    if not _policy_lock.acquire(timeout=POLICY_LOCK_TIMEOUT):
        raise HTTPException(503, "Operator login unavailable")
    try:
        if _policy_cache is not None:
            cached_key, expires, domain = _policy_cache
            if key == cached_key and monotonic() < expires:
                if domain is None:
                    raise HTTPException(503, "Operator login unavailable")
                return domain
        try:
            domain = check_policy(*key)
        except HTTPException:
            _policy_cache = (key, monotonic() + POLICY_FAILURE_TTL, None)
            raise
        _policy_cache = (key, monotonic() + POLICY_TTL, domain)
        return domain
    finally:
        _policy_lock.release()


def check_policy(pool, client_id, callback):
    region = pool.split("_", 1)[0]
    try:
        cognito = boto3.client(
            "cognito-idp", region_name=region,
            config=Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 2}),
        )
        policy = cognito.get_user_pool_mfa_config(UserPoolId=pool)
        pool_info = cognito.describe_user_pool(UserPoolId=pool)["UserPool"]
        domain = pool_info.get("Domain")
        domain_info = cognito.describe_user_pool_domain(Domain=domain)["DomainDescription"] if domain else {}
        client = cognito.describe_user_pool_client(
            UserPoolId=pool, ClientId=client_id
        )["UserPoolClient"]
    except (BotoCoreError, ClientError):
        raise HTTPException(503, "Operator login unavailable") from None
    if (
        policy.get("MfaConfiguration") != "ON"
        or not policy.get("SoftwareTokenMfaConfiguration", {}).get("Enabled")
        or policy.get("SmsMfaConfiguration")
        or policy.get("EmailMfaConfiguration")
        or not pool_info.get("AdminCreateUserConfig", {}).get("AllowAdminCreateUserOnly")
        or domain_info.get("UserPoolId") != pool
        or domain_info.get("ManagedLoginVersion") != 2
        or domain_info.get("Status") != "ACTIVE"
        or client.get("SupportedIdentityProviders") != ["COGNITO"]
        or not client.get("AllowedOAuthFlowsUserPoolClient")
        or client.get("AllowedOAuthFlows") != ["code"]
        or "openid" not in client.get("AllowedOAuthScopes", [])
        or client.get("ClientSecret")
        or callback not in client.get("CallbackURLs", [])
    ):
        raise HTTPException(503, "Operator login policy unavailable")
    return f"https://{domain}.auth.{region}.amazoncognito.com"


def start():
    pool, client, _ = config()
    callback = origin("GRIGO_CONTROL_ORIGIN") + FLOW_PATH + "/callback"
    domain = checked_domain(pool, client, callback)
    state, verifier, browser = token_urlsafe(), token_urlsafe(48), token_urlsafe()
    now = int(time())
    with login_store() as conn:
        conn.execute(
            "INSERT INTO logins VALUES ('admin', 'cognito-flow', ?, ?, ?, ?)",
            (digest(state), digest(browser), verifier, now + FLOW_TTL),
        )
    challenge = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    response = RedirectResponse(domain + "/oauth2/authorize?" + urlencode({
        "client_id": client,
        "redirect_uri": callback,
        "response_type": "code",
        "scope": "openid",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "login",
        "acr_values": TOTP_LEVEL,
    }), headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    response.set_cookie(FLOW_COOKIE, browser, path=FLOW_PATH, max_age=FLOW_TTL,
                        secure=True, httponly=True, samesite="lax")
    return response


def finish(request: Request, cookie, cookie_path):
    if not enabled():
        raise HTTPException(404, "Operator login unavailable")
    studio = origin("GRIGO_STUDIO_ORIGIN")
    state = request.query_params.get("state", "")
    browser = request.cookies.get(FLOW_COOKIE, "")
    code = request.query_params.get("code", "")
    request_id = token_urlsafe(16)
    response = RedirectResponse(studio + "/admin?login=failed", headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    })
    response.delete_cookie(FLOW_COOKIE, path=FLOW_PATH, secure=True, httponly=True, samesite="lax")
    if not state or not browser or len(state) > 128 or len(browser) > 128:
        LOG.warning("ADMIN_COGNITO result=failed request_id=%s", request_id)
        return response
    with login_store() as conn:
        row = conn.execute(
            """DELETE FROM logins WHERE site='admin' AND kind='cognito-flow'
               AND id=? AND provider=? RETURNING value, expires""",
            (digest(state), digest(browser)),
        ).fetchone()
    if not row or not code or len(code) > 4096:
        LOG.warning("ADMIN_COGNITO result=failed request_id=%s", request_id)
        return response
    try:
        pool, client, subject = config()
        callback = origin("GRIGO_CONTROL_ORIGIN") + FLOW_PATH + "/callback"
        domain = checked_domain(pool, client, callback)
        token_response = httpx.post(domain + "/oauth2/token", data={
            "grant_type": "authorization_code",
            "client_id": client,
            "redirect_uri": callback,
            "code": code,
            "code_verifier": row[0],
        }, timeout=5)
        token_response.raise_for_status()
        tokens = token_response.json()
        access_token = tokens["access_token"]
        # The ID token comes directly from the pool token endpoint over HTTPS.
        payload = tokens["id_token"].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        authenticated = claims.get("auth_time")
        methods = claims.get("amr")
        now = int(time())
        region = pool.split("_", 1)[0]
        if (
            claims.get("iss") != f"https://cognito-idp.{region}.amazonaws.com/{pool}"
            or claims.get("aud") != client
            or claims.get("token_use") != "id"
            or claims.get("acr") != TOTP_LEVEL
            or not isinstance(methods, list)
            or not all(method in methods for method in ("pwd", "otp", "mfa"))
            or type(authenticated) is not int
            or not row[1] - FLOW_TTL <= authenticated <= now
        ):
            raise ValueError("Operator authentication is not current")
        profile = httpx.get(domain + "/oauth2/userInfo", headers={
            "Authorization": "Bearer " + access_token,
        }, timeout=5)
        profile.raise_for_status()
        verified = profile.json().get("sub")
    except (HTTPException, httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError, IndexError, binascii.Error):
        LOG.warning("ADMIN_COGNITO result=failed request_id=%s", request_id)
        return response
    if claims.get("sub") != subject or verified != subject:
        LOG.warning("ADMIN_COGNITO result=denied request_id=%s", request_id)
        response.headers["Location"] = studio + "/admin?login=denied"
        return response
    sid = token_urlsafe()
    now = int(time())
    with login_store() as conn:
        conn.execute(
            "INSERT INTO logins VALUES ('admin', ?, ?, ?, ?, ?)",
            (SESSION_KIND, digest(sid), session_generation(pool, client),
             json.dumps([subject, now]), now + SESSION_TTL),
        )
        conn.execute(
            "INSERT INTO logins VALUES ('admin', ?, ?, '', ?, ?)",
            (MFA_KIND, digest(sid), str(authenticated), authenticated + MFA_TTL),
        )
    LOG.warning("ADMIN_COGNITO result=ok request_id=%s subject=%s", request_id, subject)
    response.headers["Location"] = studio + "/admin"
    response.set_cookie(cookie, sid, max_age=SESSION_TTL, path=cookie_path,
                        secure=True, httponly=True, samesite="strict")
    return response


def mfa_expiry(sid):
    """When the MFA of this session stops being recent, or None if it already has."""
    with login_store() as conn:
        row = conn.execute(
            "SELECT expires FROM logins WHERE site='admin' AND kind=? AND id=?",
            (MFA_KIND, digest(sid)),
        ).fetchone()
    return row[0] if row else None


def session_generation(pool, client):
    return digest(":".join((pool, client, getenv("GRIGO_ADMIN_SESSION_GENERATION", "1"))))


def session_subject(sid, *, active):
    pool, client, subject = config()
    generation = session_generation(pool, client)
    now = int(time())
    with login_store() as conn:
        row = conn.execute(
            "SELECT value FROM logins WHERE site='admin' AND kind=? AND id=? AND provider=?",
            (SESSION_KIND, digest(sid), generation),
        ).fetchone()
        if row:
            user, last_seen = json.loads(row[0])
            if user == subject and now - last_seen < IDLE_TTL:
                if active:
                    conn.execute(
                        "UPDATE logins SET value=? WHERE site='admin' AND kind=? AND id=?",
                        (json.dumps([subject, now]), SESSION_KIND, digest(sid)),
                    )
                return subject
    raise HTTPException(401, "Login required")
