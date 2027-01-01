"""Explicitly enabled, loopback-only rehearsals with mock identities and SQLite."""
import os

from fastapi import HTTPException, Request, Response

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
LOCAL_ORIGINS = {"http://127.0.0.1:3000", "http://127.0.0.1:3001"}


def enabled(flag: str) -> bool:
    return (
        os.getenv(flag) == "1"
        and os.getenv("GRIGO_AI_MODE", "mock") == "mock"
        and os.getenv("GRIGO_AUTH_MODE", "mock") == "mock"
        and os.getenv("GRIGO_FOUNDER_AUTH_MODE", "mock") == "mock"
        and os.getenv("GRIGO_STORAGE", "sqlite") == "sqlite"
        and os.getenv("GRIGO_SPLIT_DB_TEST") != "1"
        and not os.getenv("GRIGO_PUBLISH_STACK")
        and not os.getenv("GRIGO_OAUTH_SECRET_ARN")
    )


def local_only(flag: str):
    def guard(request: Request, response: Response):
        if (not enabled(flag) or request.url.hostname not in LOOPBACK
                or not request.client or request.client.host not in LOOPBACK):
            raise HTTPException(404)
        origin = request.headers.get("origin")
        if origin is not None and origin not in LOCAL_ORIGINS:
            raise HTTPException(403, "LOCAL_ORIGIN_REQUIRED")
        response.headers["Cache-Control"] = "no-store"

    return guard
