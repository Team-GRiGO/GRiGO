from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from main import app
from packages import credits
from packages.local import db
from packages.login import Founder

client = TestClient(app)
site = "founder-a"
root = "/v1/sites/founder-a/"
headers = {"Authorization": "Bearer dev-a"}


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_AI_MODE", "mock")
    monkeypatch.setenv("GRIGO_DELAY", "0")


def run(key):
    return client.post(
        root + "generations",
        json={"prompt": "꽃집 소개"},
        headers={**headers, "Idempotency-Key": key},
    )


def read():
    return client.get(root + "credits", headers=headers).json()


def test_last_credit_and_replay():
    with db() as c:
        credits.grant(c, site, "first", "generate", 1)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(run, ["one", "two"]))
    assert sorted(r.status_code for r in results) == [202, 429]
    key = ["one", "two"][next(i for i, r in enumerate(results) if r.status_code == 202)]
    assert run(key).status_code == 202
    assert read()["usage"]["generate"] == 1
    assert read()["remaining"]["generate"] == 0
    with db() as c:
        for _ in range(2):
            credits.grant(c, site, "again", "generate", 1)
    assert run("third").status_code == 202
    assert read()["remaining"]["generate"] == 0


def test_refund_and_free_access():
    assert run("free").status_code == 202
    assert read()["remaining"]["generate"] is None
    with db() as c:
        credits.grant(c, site, "test", "edit", 1)
        credits.reserve(c, site, "job", "edit")
        credits.settle(c, site, "job", False)
        credits.settle(c, site, "job", False)
    assert read()["remaining"]["edit"] == 1
    choice = dict(unit="month", reason="매일 수정")
    assert (
        client.post(
            root + "credits/preference", json=choice, headers=headers
        ).status_code
        == 200
    )
    assert read()["preference"] == choice
    assert (
        client.get(
            root + "credits", headers={"Authorization": "Bearer dev-b"}
        ).status_code
        == 403
    )


def test_operator_estimate_includes_retries_and_missing_rates():
    from packages.admin_login import operator, Operator

    with credits.measure() as calls:
        for i in (1, 2):
            credits.meter(
                dict(model="example", input=1000000, output=0, cached=100000), i, 1
            )
    with db() as c:
        credits.reserve(c, site, "sample", "edit")
        credits.settle(c, site, "sample", True, calls)
    url = "/v1/admin/sites/founder-a/cost-estimate"
    body = dict(
        storage=2,
        traffic=3,
        server=4,
        rates={"example": dict(fresh=100, cached=50, cache_write=0, output=0, image=5)},
    )
    assert client.post(url, json=body).status_code in (401, 403)
    app.dependency_overrides[operator] = lambda: Operator(role="admin", userId="ops")
    try:
        result = client.post(url, json=body).json()
        assert result["monthlyKrw"] == 9
        assert result["actions"]["edit"]["marginKrw"] == {"500": 300, "1000": 800}
        assert (
            client.post(url, json={"rates": {}}).json()["actions"]["edit"]["marginKrw"]
            is None
        )
    finally:
        del app.dependency_overrides[operator]


@pytest.mark.parametrize("cancelled", [True, False])
def test_late_metering_refunds_once_and_keeps_failure(monkeypatch, cancelled):
    import jobs
    from packages.local import get, put
    from packages.sitespec import A
    from workers.ai import provider
    import time

    with db() as c:
        credits.grant(c, site, "first", "generate", 1)
        credits.reserve(c, site, "late", "generate")
        put(c, site, "job", "late", dict(jobId="late", status="running", startedAt=time.time()))

    def generate(*args, **kwargs):
        if cancelled:
            jobs.cancel(site, "late")
        else:
            monkeypatch.setenv("GRIGO_TIMEOUT", "0")
            with db() as c:
                jobs.current(c, site, "late")
        credits.meter(dict(model="example", input=10, output=1), 1, 0)
        return A["spec"]

    monkeypatch.setattr(provider, "generate", generate)
    jobs.finish(site, "late", "test", None, 0)
    with db() as c:
        row = get(c, site, "credit-job", "late")
        credits.settle(c, site, "late", True, row["calls"])
        assert get(c, site, "job", "late")["status"] == "failed"
    data = read()
    assert data["remaining"]["generate"] == 1
    assert data["usage"]["generate"] == 0
    assert data["history"] == [row]
    assert row["calls"][0]["input"] == 10 and not row["saved"]


@pytest.mark.parametrize("form", [False, True])
def test_unchanged_edit_refunds_trial_credit(monkeypatch, form):
    import jobs
    import time
    from packages.sitespec import A
    from packages.local import put

    def unchanged(**kwargs):
        return dict(spec=kwargs["spec"], reason=None if form else "unsupported", form=form)

    monkeypatch.setattr("workers.ai.edit.edit", unchanged)
    with db() as c:
        credits.grant(c, site, "one", "edit", 1)
        credits.reserve(c, site, "noop", "edit")
        put(c, site, "job", "noop", dict(jobId="noop", status="running", startedAt=time.time()))
    jobs.finish(site, "noop", "test", None, 0, edit=dict(spec=A["spec"], request="test"))
    summary = read()
    assert summary["remaining"]["edit"] == 1
    assert summary["usage"]["edit"] == 0
    assert credits.estimate(summary["history"], {})["edit"]["averageKrw"] == 0


def test_cancel_before_model_distinguishes_no_call_from_unknown():
    import jobs
    import time
    from packages.local import put

    with db() as c:
        credits.reserve(c, site, "early", "generate")
        put(c, site, "job", "early", dict(jobId="early", status="running", startedAt=time.time()))
    jobs.cancel(site, "early")
    assert credits.estimate(read()["history"], {})["generate"]["unknown"] == 1
    jobs.finish(site, "early", "test", None, 0)
    assert credits.estimate(read()["history"], {})["generate"]["averageKrw"] == 0


@pytest.mark.parametrize("action", credits.ACTIONS)
def test_account_trial_is_shared_and_refunded_once(monkeypatch, action):
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setenv("GRIGO_AI_CREDIT_PRICE", "0")
    user = Founder(userId="shared", provider="google", name=None, profileImageUrl=None)
    with db() as c:
        credits.grant(c, "a", "legacy", action, 5)
        assert not credits.can_assist(c, "a", user, action)
        with pytest.raises(HTTPException) as denied:
            credits.reserve(c, "a", "unfunded", action, caller=user)
        assert denied.value.status_code == 429
        monkeypatch.setenv("GRIGO_AI_TRIAL_" + action.upper(), "2")
        assert credits.can_assist(c, "a", user, action)
        credits.reserve(c, "a", "one", action, caller=user)
        credits.reserve(c, "b", "two", action, caller=user)
        assert credits.summary(c, "a", user)["remaining"][action] == 0
        with pytest.raises(HTTPException):
            credits.reserve(c, "b", "three", action, caller=user)
        credits.settle(c, "a", "one", False)
        credits.settle(c, "a", "one", False)
        credits.settle(c, "b", "two", True)
        assert credits.summary(c, "b", user)["remaining"][action] == 1
        assert credits.balance(c, "a")[action] == 5
