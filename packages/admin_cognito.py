"""Managed Cognito login for the dedicated operations user pool."""

import base64
import binascii
import json
import logging
from hashlib import sha256
from os import getenv
from secrets import token_urlsafe
from threading import BoundedSemaphore, Lock
from time import monotonic, time
from urllib.parse import urlencode

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
from starlette.background import BackgroundTask

from packages import operator_audit
from packages.local import db, get, put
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
# The last authenticator reset: {"at", "requestId"}, where requestId is None once re-registered.
RECOVERY = ("admin", "mfa-recovery", "current")
RECOVERY_EVENT = "operator-mfa-recovery"
CLAIM_TTL = 60  # longer than one audit write can take
LOG = logging.getLogger(__name__)
_policy_lock = Lock()
# Anyone can cause failures, so a slow audit of them must not use up the server's threads.
_failure_audits = BoundedSemaphore(4)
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
    # Anyone can send a callback for a login that never began here. It stays out of the audit.
    if not state or not browser or len(state) > 128 or len(browser) > 128:
        return record(response, "failed", request_id, audit=False)
    with login_store() as conn:
        row = conn.execute(
            """DELETE FROM logins WHERE site='admin' AND kind='cognito-flow'
               AND id=? AND provider=? RETURNING value, expires""",
            (digest(state), digest(browser)),
        ).fetchone()
    if not row:
        return record(response, "failed", request_id, audit=False)
    if not code or len(code) > 4096:
        return record(response, "failed", request_id)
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
        return record(response, "failed", request_id)
    if claims.get("sub") != subject or verified != subject:
        response.headers["Location"] = studio + "/admin?login=denied"
        return record(response, "denied", request_id)
    sid = token_urlsafe()
    now = int(time())
    started = row[1] - FLOW_TTL
    with login_store() as conn:
        # It may have used the authenticator that was deleted meanwhile.
        if started <= (get(conn, *RECOVERY) or {}).get("at", 0):
            return record(response, "failed", request_id)
        conn.execute(
            "INSERT INTO logins VALUES ('admin', ?, ?, ?, ?, ?)",
            (SESSION_KIND, digest(sid), session_generation(pool, client),
             json.dumps([subject, now]), now + SESSION_TTL),
        )
        conn.execute(
            "INSERT INTO logins VALUES ('admin', ?, ?, '', ?, ?)",
            (MFA_KIND, digest(sid), str(authenticated), authenticated + MFA_TTL),
        )
    response.headers["Location"] = studio + "/admin"
    response.set_cookie(cookie, sid, max_age=SESSION_TTL, path=cookie_path,
                        secure=True, httponly=True, samesite="strict")
    return record(response, "ok", request_id, subject, started)


def record(response, result, request_id, subject=None, started=0, audit=True):
    """Log the outcome now and audit it after the response, so the audit cannot hold up a login."""
    LOG.warning("ADMIN_COGNITO result=%s request_id=%s%s", result, request_id,
                f" subject={subject}" if subject else "")
    if audit and operator_audit.enabled():
        response.background = BackgroundTask(audit_login, result, request_id, subject, started)
    return response


def audit_login(result, request_id, subject, started):
    limited = result == "failed"  # the other results need a real Cognito login
    if limited and not _failure_audits.acquire(blocking=False):
        LOG.error("ADMIN_AUDIT result=skipped request_id=%s", request_id)
        return
    try:
        operator_audit.write("operator-login", result, request_id,
                             **({"operator": subject} if subject else {}))
    except Exception as exc:  # noqa: BLE001 - the login is already answered
        LOG.error("ADMIN_AUDIT result=failed request_id=%s error=%s", request_id, type(exc).__name__)
    finally:
        if limited:
            _failure_audits.release()
    if result == "ok":
        try:
            audit_registration(subject, started)
        except Exception as exc:  # noqa: BLE001 - the next login tries again
            LOG.error("ADMIN_AUDIT result=failed request_id=%s error=%s", request_id, type(exc).__name__)


def audit_registration(subject, started):
    """A login begun after a reset proves that a new authenticator was registered."""
    with db() as conn:
        recovery = get(conn, *RECOVERY)
        if (not recovery or not recovery["requestId"] or started <= recovery["at"]
                or time() - recovery.get("claimed", 0) < CLAIM_TTL):
            return
        # Another server may handle a login at the same moment. Only one of them writes the event.
        claim = recovery | {"claimed": time()}
        put(conn, *RECOVERY, claim)
    stored = False
    try:
        operator_audit.write(RECOVERY_EVENT, "re-registered", recovery["requestId"], operator=subject)
        stored = True
    finally:
        with db() as conn:
            if get(conn, *RECOVERY) == claim:
                put(conn, *RECOVERY, recovery | ({"requestId": None} if stored else {"claimed": 0}))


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
