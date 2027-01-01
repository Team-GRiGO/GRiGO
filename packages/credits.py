"""Site trial credits. All writes share the job/result database transaction."""

import time
from contextvars import ContextVar
from fastapi import HTTPException
from packages.local import get, put
from contextlib import contextmanager

_calls = ContextVar("job_calls", default=None)


@contextmanager
def measure():
    calls = []
    token = _calls.set(calls)
    try:
        yield calls
    finally:
        _calls.reset(token)


def meter(used, attempt, images):
    calls = _calls.get()
    if calls is not None:
        fields = ("model", "input", "cached", "cache_write", "output", "result")
        calls.append(
            dict({k: used.get(k) for k in fields}, attempt=attempt, images=images)
        )


ACTIONS = ("generate", "edit", "recommend")


def balance(c, site):
    return get(c, site, "credits", "balance") or {action: None for action in ACTIONS}


def grant(c, site, grant_id, action, amount):
    """Internal test grant. No public funding endpoint."""
    if action not in ACTIONS or type(amount) is not int or amount <= 0:
        raise ValueError("invalid test grant")
    previous = get(c, site, "credit-grant", grant_id)
    entry = dict(action=action, amount=amount)
    if previous:
        if previous != entry:
            raise ValueError("grant id reused")
        return
    remaining = balance(c, site)
    remaining[action] = (remaining[action] or 0) + amount
    put(c, site, "credits", "balance", remaining)
    put(c, site, "credit-grant", grant_id, entry)


def reserve(c, site, job, action):
    if get(c, site, "credit-job", job):
        raise HTTPException(409, "job already reserved")
    remaining = balance(c, site)
    trial = remaining[action] is not None
    if trial:
        if remaining[action] == 0:
            raise HTTPException(429, "Trial credits exhausted")
        remaining[action] -= 1
        put(c, site, "credits", "balance", remaining)
    put(c, site, "credit-job", job, dict(jobId=job, action=action, trial=trial, at=time.time()))


def settle(c, site, job, saved, calls=()):
    entry = get(c, site, "credit-job", job)
    if not entry:
        return
    if "saved" in entry:
        # A cancelled or timed-out call can return metering after the refund.
        if calls and not entry.get("calls"):
            entry["calls"] = list(calls)
            put(c, site, "credit-job", job, entry)
            history = get(c, site, "credits", "history") or []
            for row in history:
                if row.get("jobId") == job:
                    row["calls"] = entry["calls"]
                    put(c, site, "credits", "history", history)
                    break
        return
    entry["calls"] = list(calls)
    action = entry["action"]
    if entry["trial"] and not saved:
        remaining = balance(c, site)
        remaining[action] += 1
        put(c, site, "credits", "balance", remaining)
    put(c, site, "credit-job", job, dict(entry, saved=saved))
    usage = get(c, site, "credits", "usage") or dict.fromkeys(ACTIONS, 0)
    if saved:
        usage[action] += 1
        put(c, site, "credits", "usage", usage)
    history = get(c, site, "credits", "history") or []
    put(c, site, "credits", "history", [dict(entry, saved=saved), *history[:19]])


def summary(c, site):
    return dict(
        remaining=balance(c, site),
        usage=get(c, site, "credits", "usage") or dict.fromkeys(ACTIONS, 0),
        history=get(c, site, "credits", "history") or [],
        preference=get(c, site, "credits", "preference"),
    )


def call_cost(call, rates):
    rate = rates.get(call["model"])
    if not rate or call["input"] is None or call["output"] is None:
        return None
    cached, written = call["cached"] or 0, call["cache_write"] or 0
    fresh = call["input"] - cached - written
    if min(fresh, cached, written, call["output"]) < 0:
        return None
    tokens = (
        fresh * rate["fresh"]
        + cached * rate["cached"]
        + written * rate["cache_write"]
        + call["output"] * rate["output"]
    )
    return tokens / 1_000_000 + call["images"] * rate["image"]


def estimate(history, rates):
    result = {}
    for action in ACTIONS:
        rows = [entry for entry in history if entry["action"] == action]
        costs = []
        for entry in rows:
            calls = [call_cost(call, rates) for call in entry.get("calls", [])]
            if calls and None not in calls:
                costs.append(sum(calls))
        successful = sum(entry["saved"] for entry in rows)
        # Include failed attempts in the cost per saved result.
        unit = (
            sum(costs) / successful if successful and len(costs) == len(rows) else None
        )
        result[action] = dict(
            samples=len(costs),
            unknown=len(rows) - len(costs),
            averageKrw=sum(costs) / len(costs) if costs else None,
            highestKrw=max(costs, default=None),
            perSavedKrw=unit,
            marginKrw={str(price): price - unit for price in (500, 1000)}
            if unit is not None
            else None,
        )
    return result
