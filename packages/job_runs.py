"""Fence resumed AI jobs and reuse model replies without sending a paid call twice."""
import base64
import hashlib
import json
import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import count

execution = ContextVar("job_execution", default=None)


@contextmanager
def running(site, job, token):
    reset = execution.set((site, job, token, count(1)))
    try:
        yield
    finally:
        execution.reset(reset)


def owns(c, site, job, token):
    from packages.local import get

    return token is None or get(c, site, "job-run", job) == token


def active(c):
    from packages.local import get

    run = execution.get()
    if run is None:
        return True
    site, job, token, _ = run
    return (
        owns(c, site, job, token)
        and (get(c, site, "job-lease", job) or 0) > time.time()
        and (get(c, site, "job", job) or {}).get("status") == "running"
    )


def _can_checkpoint_late(c, site, job, token):
    """Only the original owner may finish a pending call, never renew its lease."""
    from packages.local import blocked, get

    if not token or not owns(c, site, job, token):
        return False
    item = get(c, site, "job", job) or {}
    if item.get("jobId") != job or item.get("status") != "running" or blocked(c, site, "ai"):
        return False
    # Status polling may have pruned the expired lease. Legacy jobs without
    # a durable input cannot be recovered and must not gain a new checkpoint.
    return c.execute(
        "SELECT 1 FROM records WHERE site=? AND kind='job-input' AND id=?", (site, job)
    ).fetchone() is not None


def model_call(call, rules, parts, seconds, used, *, tokens, kind):
    run = execution.get()
    if run is None:
        return call(rules, parts, seconds, used)
    from packages.local import db, get, put

    site, job, token, sequence = run
    index = next(sequence)
    key = f"{job}:{index}"
    # Include bytes and call settings so a deployment cannot replay a different request.
    data = [rules, [{"image": base64.b64encode(p).decode()} if isinstance(p, bytes) else {"text": p} for p in parts],
            tokens, kind]
    digest = hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()
    intent = {"digest": digest}
    with db() as c:
        if not active(c):
            raise RuntimeError("job execution stopped")
        saved = get(c, site, "job-call", key)
        if saved and saved.get("digest") == digest and "reply" in saved:
            if "order" in used:
                next(used["order"])
            return base64.b64decode(saved["reply"])
        meta = get(c, site, "job-meta", job) or {}
        unknown = saved is not None or index <= meta.get("lastModelIntent", 0)
        if unknown:
            put(c, site, "job-meta", job, {**meta, "recovery": "MODEL_RESULT_UNKNOWN"})
        else:
            # Keep only the ordinal in metadata. Losing the individual intent
            # row must not make an already attempted call look like a new one.
            put(c, site, "job-meta", job, {**meta, "lastModelIntent": index})
            put(c, site, "job-call", key, intent)
    if unknown:
        # shortcut: ambiguous sends stop recovery; resume them only with provider-side lookup.
        raise RuntimeError("model result unknown; refusing duplicate call")
    raw = call(rules, parts, seconds, used)
    stopped = False
    try:
        with db() as c:
            stopped = not active(c)
            if not stopped or _can_checkpoint_late(c, site, job, token):
                if get(c, site, "job-call", key) == intent:
                    put(c, site, "job-call", key, {**intent, "reply": base64.b64encode(raw).decode()})
                else:
                    stopped = True
    except Exception as error:  # noqa: BLE001
        # The final result still checks ownership in its transaction.
        logging.getLogger(__name__).warning("model checkpoint not saved: %s", type(error).__name__)
    if stopped:
        # Only a new lease can validate the saved bytes and complete the job.
        raise RuntimeError("job execution stopped")
    return raw
