"""Single-host HTTPS origin. Run with the repository root on PYTHONPATH."""
import json
import mimetypes
import os
from pathlib import Path

from fastapi import Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from infra.ec2 import staging

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = os.getenv("GRIGO_CONTROL_ORIGIN", "")
mimetypes.add_type("image/webp", ".webp")  # Python 3.12 does not know the section photos

def validate_origin():
    if not ORIGIN.startswith("https://") or "/" in ORIGIN[8:]:
        raise RuntimeError("HTTPS origin required")


def configure():
    for name in ("GRIGO_AUTH_MODE", "GRIGO_FOUNDER_AUTH_MODE"):
        os.environ[name] = "oauth"
    for role in ("CONTROL", "RUNTIME", "STUDIO", "PUBLIC"):
        os.environ[f"GRIGO_{role}_ORIGIN"] = ORIGIN
    os.environ.setdefault("GRIGO_FORMS_API_ORIGIN", ORIGIN)
    os.environ["GRIGO_ROLE"] = "all"
    marker = ROOT / ".naver-enabled"
    naver = ORIGIN == "https://grigo.site" and marker.is_file() and marker.read_text().strip() == "1"
    os.environ["GRIGO_ENABLE_NAVER"] = "1" if naver else "0"
    os.environ["GRIGO_AI_MODE"] = "openai"
    # GRIGO_SECTIONS=0 in alpha.env goes back to pages of plain text blocks.
    os.environ.setdefault("GRIGO_SECTIONS", "1")
    # Temporary: team only. Without the setting nobody but the A/B founders gets in.
    os.environ.setdefault("GRIGO_TEAM_USER_IDS", "")
    if not os.getenv("GRIGO_OPENAI_SECRET_ARN"):
        raise RuntimeError("OpenAI secret reference required")


def create_app():
    validate_origin()
    revision = staging.revision(ROOT, ORIGIN)
    configure()
    if revision:
        os.environ["GRIGO_TRAFFIC_METRICS"] = "0"  # staging must not add to the production counts
    import boto3

    providers = ["google", "kakao"]
    if os.environ["GRIGO_ENABLE_NAVER"] == "1":
        providers.append("naver")
    secret = boto3.client("secretsmanager", region_name="ap-northeast-2")
    try:
        data = json.loads(secret.get_secret_value(SecretId=os.environ["GRIGO_OAUTH_SECRET_ARN"])["SecretString"])
        for provider in providers:
            for suffix in ("CLIENT_ID", "CLIENT_SECRET"):
                name = f"{provider.upper()}_{suffix}"
                if not isinstance(data[name], str) or not data[name].strip():
                    raise ValueError()
                os.environ[name] = data[name].strip()
    except Exception:  # noqa: BLE001 - keep provider errors and secret payloads private
        raise RuntimeError("OAuth secret unavailable or incomplete") from None

    import runtime
    from admin import router as admin
    from booking import router as booking
    from catalog_items import router as catalog_items
    from customers import router as customers
    from fastapi import FastAPI
    from files import router as files
    from jobs import router as jobs
    from marketplace import router as marketplace
    from ordering import router as ordering
    from releases import router as releases
    from submissions import router as submissions
    from support_chat import router as support_chat
    from voice import router as voice

    from packages import traffic
    from packages.login import login_router

    app = FastAPI(openapi_url=None)
    app.include_router(login_router(founder=True))
    app.include_router(jobs)
    app.include_router(marketplace)
    app.include_router(files)
    app.include_router(releases)
    app.include_router(submissions)
    app.include_router(customers)
    app.include_router(booking)
    app.include_router(catalog_items)
    app.include_router(ordering)
    app.include_router(voice)
    app.include_router(admin)
    app.include_router(support_chat)
    app.include_router(login_router(founder=False))
    app.include_router(runtime.host_router)
    app.include_router(runtime.booking_router)
    app.include_router(runtime.catalog_router)
    app.include_router(runtime.ordering_router)
    app.include_router(runtime.voice_router)
    app.get("/sites/{siteId}", response_model=runtime.Public, response_model_exclude_none=True)(runtime.public)
    app.get("/sites/{siteId}/images/{assetId}", response_class=runtime.Response)(runtime.published_image)
    app.post("/sites/{siteId}/events", status_code=204)(runtime.events)
    app.post("/sites/{siteId}/submissions", status_code=201)(runtime.submit)

    starts = {
        f"{prefix}/{provider}/start"
        for prefix in ("/v1/auth", "/auth")
        for provider in providers
    }

    @app.middleware("http")
    async def protect(request, call_next):
        from starlette.concurrency import run_in_threadpool

        from packages.forms import (
            static_cors_headers,
            static_origin_allowed,
            submission_site_id,
        )

        path = request.url.path.rstrip("/")
        if revision and request.headers.get("host", "").lower() not in {"staging.grigo.site", "staging.grigo.site:443"}:
            return Response(status_code=421, headers={"Cache-Control": "no-store"})
        origin = request.headers.get("origin")
        sub_site = submission_site_id(path)
        static_sub_origin = (
            origin
            if sub_site
            and origin
            and origin != ORIGIN
            and await run_in_threadpool(static_origin_allowed, sub_site, origin)
            else None
        )
        if request.method == "OPTIONS" and static_sub_origin:
            response = Response(status_code=204, headers=static_cors_headers(static_sub_origin, preflight=True))
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Frame-Options"] = "DENY"
            return response
        if (request.method not in ("GET", "HEAD", "OPTIONS")
                and origin != ORIGIN and not (request.method == "POST" and static_sub_origin)):
            return Response(status_code=403)
        # CloudFront replaces Host. Canonicalize before creating the state
        # cookie even when the EC2 origin cannot see the viewer hostname.
        if (ORIGIN == "https://grigo.site" and request.method == "GET" and path in starts
                and (request.query_params.get("_root") != "1" or request.url.hostname == "api.grigo.site")):
            query = request.url.include_query_params(_root="1").query
            response = RedirectResponse(f"{ORIGIN}{path}?{query}", status_code=307)
        else:
            response = await call_next(request)
        if static_sub_origin:
            for k, v in static_cors_headers(static_sub_origin).items():
                response.headers[k] = v
        if revision:
            response.headers["X-GRiGO-Environment"] = "staging"
            response.headers["X-GRiGO-Revision"] = revision
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        # Revalidate only currently published media. Preview and error responses stay private.
        if not (request.scope.get("endpoint") is runtime.published_image
                and response.status_code in (200, 304) and response.headers.get("ETag")):
            response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    traffic.install(app)  # after protect, so requests it refuses are counted too
    studio = ROOT / "apps/studio/out"
    runtime_web = ROOT / "apps/runtime-web/out"

    @app.get("/", include_in_schema=False)
    def home(request: Request, site: str | None = None):
        # Keep legacy bookmarks on the host that receives the session cookie.
        if ORIGIN == "https://grigo.site" and request.url.hostname == "api.grigo.site":
            return RedirectResponse(ORIGIN + "/" + ("?" + request.url.query if request.url.query else ""),
                                    status_code=307)
        return FileResponse((runtime_web if site is not None else studio) / "index.html")

    # Only named Studio exports are public. Neither a login nor a site id is required.
    @app.api_route("/privacy", methods=["GET", "HEAD"], include_in_schema=False)
    def privacy_page():
        return FileResponse(studio / "privacy.html")

    @app.api_route("/marketplace", methods=["GET", "HEAD"], include_in_schema=False)
    def marketplace_page():
        return FileResponse(studio / "marketplace.html")

    @app.api_route("/terms", methods=["GET", "HEAD"], include_in_schema=False)
    def terms_page():
        return FileResponse(studio / "terms.html")

    @app.api_route("/admin", methods=["GET", "HEAD"], include_in_schema=False)
    def admin_page():
        return FileResponse(studio / "admin.html")

    app.mount("/class", StaticFiles(directory=runtime_web, html=True))
    app.mount("/", StaticFiles(directory=studio, html=True))
    return app
