"""Account trial credits. All writes share the job/result database transaction."""

import json
import os
import time
from contextvars import ContextVar
from fastapi import HTTPException
from packages import marketplace
from packages.costs import token_cost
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


# Recommendations run synchronously without a running-jobs row. Allow for
# the model deadline plus DB contention before treating a reservation as lost.
RECOMMEND_TIMEOUT = 60


def pending_recommendations(c, site):
    pending = get(c, site, "credits", "pending-recommendations")
    if pending is None:
        # Rebuild once for sites with reservations from before the index.
        pending = {}
        for (data,) in c.execute(
            "SELECT data FROM records WHERE site=? AND kind=?", (site, "credit-job")
        ):
            entry = json.loads(data)
            if entry["action"] == "recommend" and "saved" not in entry:
                pending[entry["jobId"]] = entry["at"]
        put(c, site, "credits", "pending-recommendations", pending)
    return pending


def recover_recommendations(c, site):
    cutoff = time.time() - RECOMMEND_TIMEOUT
    for job, started in pending_recommendations(c, site).items():
        if started <= cutoff:
            settle(c, site, job, False)


def trial_account(c, site, caller):
    if caller is None:  # Local dev tokens are tied to one site.
        return site
    account = "ai-trial:" + caller.userId
    for action in ACTIONS:
        key = "initial:" + action
        if get(c, account, "credit-grant", key):
            continue
        amount = int(os.getenv("GRIGO_AI_TRIAL_" + action.upper(), "0"))
        if amount > 0:
            grant(c, account, key, action, amount)
    return account


def can_assist(c, site, caller, action):
    """Check funding for unbilled preparation without spending a second credit."""
    from workers.ai.provider import LIVE

    if caller is None or os.getenv("GRIGO_AI_MODE") not in LIVE:
        return True
    if balance(c, trial_account(c, site, caller))[action]:
        return True
    price = int(os.getenv("GRIGO_AI_CREDIT_PRICE", "0"))
    if price <= 0:
        return False
    marketplace.grant(c, caller.userId)
    return marketplace.balance(c, caller.userId) >= price


def reserve(c, site, job, action, *, caller=None):
    from workers.ai.provider import LIVE

    if get(c, site, "credit-job", job):
        raise HTTPException(409, "job already reserved")
    account = trial_account(c, site, caller)
    remaining = balance(c, account)
    trial = bool(remaining[action])
    price = 0
    if trial:
        remaining[action] -= 1
        put(c, account, "credits", "balance", remaining)
    elif marketplace.reserve_ai(c, caller, site, job):
        price = get(c, site, "market-ai-reservation", job)["price"]
    elif remaining[action] == 0 or (caller is not None and os.getenv("GRIGO_AI_MODE") in LIVE):
        raise HTTPException(429, "Trial credits exhausted")
    started = time.time()
    if action == "recommend":
        pending = pending_recommendations(c, site)
        pending[job] = started
        put(c, site, "credits", "pending-recommendations", pending)
    if trial:
        put(c, site, "credit-owner", job, account)
    put(c, site, "credit-job", job, dict(
        jobId=job, action=action, trial=trial, at=started, price=price,
    ))


def settle(c, site, job, saved, calls=None):
    entry = get(c, site, "credit-job", job)
    # Jobs reserved before the growth rollout may only have a marketplace record.
    marketplace.settle_ai(c, site, job, "succeeded" if saved else "failed")
    if not entry:
        return
    if "saved" in entry:
        # A cancelled or timed-out call can return metering after the refund.
        if calls is not None and not entry.get("calls"):
            entry["calls"] = list(calls)
            entry["metered"] = True
            put(c, site, "credit-job", job, entry)
            history = get(c, site, "credits", "history") or []
            for row in history:
                if row.get("jobId") == job:
                    row.update(calls=entry["calls"], metered=True)
                    put(c, site, "credits", "history", history)
                    break
        return
    # None means the worker has not reported yet. An empty final list means zero calls.
    entry["calls"] = list(calls or [])
    entry["metered"] = calls is not None
    action = entry["action"]
    if action == "recommend":
        pending = pending_recommendations(c, site)
        pending.pop(job, None)
        put(c, site, "credits", "pending-recommendations", pending)
    if entry["trial"] and not saved:
        account = get(c, site, "credit-owner", job) or site
        remaining = balance(c, account)
        remaining[action] += 1
        put(c, account, "credits", "balance", remaining)
    put(c, site, "credit-job", job, dict(entry, saved=saved))
    usage = get(c, site, "credits", "usage") or dict.fromkeys(ACTIONS, 0)
    if saved:
        usage[action] += 1
        put(c, site, "credits", "usage", usage)
    history = get(c, site, "credits", "history") or []
    put(c, site, "credits", "history", [dict(entry, saved=saved), *history[:19]])


def summary(c, site, caller=None):
    remaining = balance(c, trial_account(c, site, caller))
    if caller is not None:
        remaining = {key: value or 0 for key, value in remaining.items()}
    return dict(
        remaining=remaining,
        usage=get(c, site, "credits", "usage") or dict.fromkeys(ACTIONS, 0),
        history=get(c, site, "credits", "history") or [],
        preference=get(c, site, "credits", "preference"),
    )


def call_cost(call, rates):
    rate = rates.get(call["model"])
    if not rate or call["input"] is None or call["output"] is None:
        return None
    tokens = token_cost(
        call["input"], call["cached"] or 0, call["cache_write"] or 0, call["output"],
        fresh_rate=rate["fresh"], read_rate=rate["cached"],
        write_rate=rate["cache_write"], output_rate=rate["output"],
    )
    return None if tokens is None else tokens + call["images"] * rate["image"]


def estimate(history, rates):
    result = {}
    for action in ACTIONS:
        rows = [entry for entry in history if entry["action"] == action]
        costs = []
        for entry in rows:
            calls = [call_cost(call, rates) for call in entry.get("calls", [])]
            if (calls or entry.get("metered")) and None not in calls:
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
