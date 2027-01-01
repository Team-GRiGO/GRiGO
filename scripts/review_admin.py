"""Local Studio review with the real operations API and disposable records only."""

import os
import sys
import tempfile
from pathlib import Path
from secrets import token_urlsafe
from time import time

ROOT = Path(__file__).resolve().parents[1]
STUDIO = "http://127.0.0.1:18211"


def seed():
    from packages.local import db, put

    with db() as conn:
        for i in range(1, 54):
            site = f"founder-{i:032d}"
            put(conn, "studio", "personal-site", f"review-{i:02d}", site)
            put(conn, site, "workspace", "name", f"Demo {i:02d}")
            job = f"{i:032d}"
            done = {"status": "succeeded"}
            if i % 7 == 0 or i == 53:
                done = {"status": "failed", "errorCode": "GENERATION_FAILED"}
            put(conn, site, "job", job, done)
            put(conn, site, "job-meta", job, {"type": "generate", "createdAt": time() - (54 - i)})
            if i in (52, 53):
                put(conn, site, "control", "ai" if i == 52 else "publish", True)


def run(folder):
    # Only this process is affected. Do not read .env, existing stores or credentials.
    for key in tuple(os.environ):
        if key.startswith(("GRIGO_", "AWS_")):
            del os.environ[key]
    os.environ.update(
        PYTHON_DOTENV_DISABLED="1", AWS_EC2_METADATA_DISABLED="true",
        GRIGO_DATA=str(folder), GRIGO_STORAGE="sqlite", GRIGO_TEAM_USER_IDS="",
        GRIGO_AI_MODE="mock", GRIGO_FOUNDER_AUTH_MODE="mock", GRIGO_AUTH_MODE="mock",
    )
    sys.path[:0] = [str(ROOT), str(ROOT / "apps/control-api")]

    import uvicorn
    from admin import router
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware
    from starlette.middleware.trustedhost import TrustedHostMiddleware
    from starlette.responses import RedirectResponse, Response

    from packages import admin_login

    # Cookies are shared across localhost ports. Leave other local sessions alone.
    admin_login.COOKIE = "grigo_admin_review_210"
    password = token_urlsafe(18)
    os.environ["GRIGO_ADMIN_ACCOUNTS"] = admin_login.entry("review", "admin", password)
    seed()
    app = FastAPI(openapi_url=None)
    app.include_router(router)
    app.add_middleware(
        CORSMiddleware, allow_origins=[STUDIO], allow_credentials=True, allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Idempotency-Key", "X-GRIGO-Background"],
    )
    @app.middleware("http")
    async def check_origin(request, call_next):
        if request.method == "POST" and request.headers.get("origin") != STUDIO:
            return Response(status_code=403)
        # Only this disposable app simulates the external identity provider.
        # Keep the real Studio button, session handling and role checks.
        if request.method == "GET" and request.url.path == "/v1/admin/cognito/start":
            if not request.headers.get("referer", "").startswith(STUDIO + "/"):
                return Response(status_code=403)
            result = RedirectResponse(STUDIO + "/admin", status_code=303)
            credentials = admin_login.Credentials(id="review", password=password)
            await admin_login.login(credentials, request, result)
            return result
        return await call_next(request)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
    print(f"Local sample only. Open {STUDIO}/admin and click the login button.", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=18210, proxy_headers=False, access_log=False)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="grigo-210-") as temp:
        run(Path(temp))
