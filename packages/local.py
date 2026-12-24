"""Loopback development only. No production identity or secrets."""

from contextlib import contextmanager
import hashlib
import json
import os
import sqlite3
from uuid import uuid4
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer
from packages.sitespec import ROOT, B

load_dotenv(ROOT / ".env")
CANDIDATE_HASH = hashlib.sha256(
    json.dumps(B["candidate"], sort_keys=True).encode()
).hexdigest()
tokens = HTTPBearer(auto_error=False)


def owner(siteId: str, auth=Depends(tokens)):
    if not auth:
        raise HTTPException(401, "local token required")
    if {"dev-a": "founder-a", "dev-b": "founder-b"}.get(auth.credentials) != siteId:
        raise HTTPException(403, "wrong site")


def app_for(name):
    app = FastAPI(title=f"GRiGO {name} · LOCAL MOCK", version="0.3.0")
    origins = ["http://127.0.0.1:3000", "http://127.0.0.1:3001"]
    if name == "runtime" and os.getenv("GRIGO_AUTH_MODE") == "oauth":
        origins = [os.getenv("GRIGO_PUBLIC_ORIGIN", "").rstrip("/")]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Idempotency-Key", "Content-Type"],
    )

    @app.get("/health")
    def health():
        return {"mode": "mock", "service": name}

    return app


@contextmanager
def db():
    path = ROOT / os.getenv("GRIGO_DATA", ".local-data")
    path.mkdir(exist_ok=True, parents=True)
    conn = sqlite3.connect(path / "mock.sqlite", timeout=5)
    try:
        with conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS records (site TEXT,kind TEXT,id TEXT,data TEXT,PRIMARY KEY(site,kind,id))"
            )
            conn.execute("BEGIN IMMEDIATE")
            yield conn
    finally:
        conn.close()


def get(c, site, kind, key):
    row = c.execute(
        "SELECT data FROM records WHERE site=? AND kind=? AND id=?", (site, kind, key)
    ).fetchone()
    return json.loads(row[0]) if row else None


def put(c, site, kind, key, data):
    c.execute(
        "INSERT OR REPLACE INTO records VALUES(?,?,?,?)",
        (site, kind, key, json.dumps(data)),
    )


def once(c, site, kind, key, body, create):
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    old = get(c, site, kind + "-key", key)
    if old:
        if old["digest"] != digest:
            raise HTTPException(409, "key reused")
        return old["result"]
    result = create(uuid4().hex)
    put(c, site, kind + "-key", key, dict(digest=digest, result=result))
    return result
