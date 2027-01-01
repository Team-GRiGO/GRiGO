"""Fence resumed AI jobs and reuse model replies without sending a paid call twice."""
import base64
import hashlib
import json
import time
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import count

from packages.local import db, get, put

execution = ContextVar("job_execution", default=None)


@contextmanager
def running(site, job, token):
    reset = execution.set((site, job, token, count(1)))
    try:
        yield
    finally:
        execution.reset(reset)


def owns(c, site, job, token):
    return token is None or get(c, site, "job-run", job) == token


def active(c):
    run = execution.get()
    if run is None:
        return True
    site, job, token, _ = run
    return (
        owns(c, site, job, token)
        and (get(c, site, "job-lease", job) or 0) > time.time()
        and (get(c, site, "job", job) or {}).get("status") == "running"
    )


def model_call(call, rules, parts, seconds, used, *, tokens, kind):
    run = execution.get()
    if run is None:
        return call(rules, parts, seconds, used)
    site, job, _, sequence = run
    key = f"{job}:{next(sequence)}"
    # Include bytes and call settings so a deployment cannot replay a different request.
    data = [rules, [{"image": base64.b64encode(p).decode()} if isinstance(p, bytes) else {"text": p} for p in parts],
            tokens, kind]
    digest = hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()
    with db() as c:
        if not active(c):
            raise RuntimeError("job execution stopped")
        saved = get(c, site, "job-call", key)
        if saved is not None:
            if saved["digest"] != digest or "reply" not in saved:
                meta = get(c, site, "job-meta", job) or {}
                put(c, site, "job-meta", job, {**meta, "recovery": "MODEL_RESULT_UNKNOWN"})
            else:
                if "order" in used:
                    next(used["order"])
                return base64.b64decode(saved["reply"])
        else:
            put(c, site, "job-call", key, {"digest": digest})
    if saved is not None:
        # shortcut: ambiguous sends stop recovery; resume them only with provider-side lookup.
        raise RuntimeError("model result unknown; refusing duplicate call")
    raw = call(rules, parts, seconds, used)
    with db() as c:
        if not active(c):
            raise RuntimeError("job execution stopped")
        put(c, site, "job-call", key, {"digest": digest, "reply": base64.b64encode(raw).decode()})
    return raw
