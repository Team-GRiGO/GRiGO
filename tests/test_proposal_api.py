import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime
from packages.local import db, put
from packages.sitespec import ROOT, B, GenerationTimeout, InvalidOutput

control = TestClient(app)
public = TestClient(runtime)
b = "/v1/sites/founder-b/"
path = b + "reports/report-b-01/proposal"
hb = {"Authorization": "Bearer dev-b", "Idempotency-Key": "request"}
candidate = deepcopy(B["current"])
candidate["blocks"][0]["text"] = "주말에 코딩을 시작해요"
ai = dict(title="제목 개선", reason="버튼 도달률이 낮아요", about="제목을 쉽게 바꿨어요")


def digest(page):
    return hashlib.sha256(json.dumps(page, sort_keys=True).encode()).hexdigest()


prepared = dict(
    prepared=True, proposalId=B["proposalId"], baseRelease="v1", current=B["current"],
    candidate=B["candidate"], candidateHash=digest(B["candidate"]),
)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT", raising=False)
    public.cookies.clear()
    analyze = Mock(return_value=dict(ai, spec=candidate))
    monkeypatch.setattr("workers.ai.analyze.analyze", analyze)
    return analyze


def proposal():
    response = control.get(path, headers=hb)
    assert response.status_code == 200
    return response.json()


def release(p, **changes):
    data = {k: p[k] for k in ("proposalId", "candidateHash", "baseRelease")}
    return control.post(b + "releases", headers=hb, json={**data, **changes})


def publish(p):
    response = release(p)
    assert response.status_code == 202
    result = control.get(b + "releases/" + response.json()["requestId"], headers=hb).json()
    assert result["status"] == "live" and result["releaseId"] == "v2"
    page = public.get("/sites/founder-b").json()
    assert page["releaseId"] == "v2" and page["spec"] == p["candidate"]


@pytest.mark.parametrize("mode", [None, "mock"])
def test_mock(mode, monkeypatch, isolated):
    # P1 저장된 시안이 없으면 기본·모의 모드는 AI를 부르지 않고 준비된 시안을 반환한다.
    if mode is None:
        monkeypatch.delenv("GRIGO_AI_MODE")
    else:
        monkeypatch.setenv("GRIGO_AI_MODE", mode)
    assert proposal() == prepared
    isolated.assert_not_called()


def test_ai_proposal(isolated):
    # P2 보고서와 현재 페이지를 한 번 분석하고 같은 시안을 재사용한다.
    p = proposal()
    isolated.assert_called_once()
    report, page = isolated.call_args.args
    for key in ("cta", "reach", "dailyVisitors"):
        assert report[key] == B[key]
    assert page == B["current"] and isolated.call_args.kwargs["seconds"] == 25
    assert p["proposalId"].startswith("ai-") and p["proposalId"] != B["proposalId"]
    assert p == dict(
        ai, prepared=False, proposalId=p["proposalId"], baseRelease="v1",
        current=B["current"], candidate=candidate, candidateHash=digest(candidate),
    )
    assert proposal() == p
    isolated.assert_called_once()


@pytest.mark.parametrize("error", [RuntimeError, GenerationTimeout, InvalidOutput, ValueError])
def test_retry(error, isolated, caplog):
    # P3 실패 내용은 숨기고 임시로 반환한 시안은 저장하지 않는다.
    caplog.set_level(logging.DEBUG)
    secret = "private-analysis-error"
    isolated.side_effect = [error(secret), isolated.return_value]
    assert proposal() == prepared
    p = proposal()
    assert p["prepared"] is False and p["candidate"] == candidate
    assert isolated.call_count == 2
    assert secret not in json.dumps(p) and secret not in caplog.text


def test_concurrent(isolated):
    # P4 첫 조회가 겹쳐도 분석은 한 번만 실행한다.
    entered, unblock = Event(), Event()

    def analyze(*args, **kwargs):
        entered.set()
        assert unblock.wait(5)
        return isolated.return_value

    isolated.side_effect = analyze
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(proposal)
        assert entered.wait(2)
        second = pool.submit(proposal)
        unblock.wait(0.1)
        unblock.set()
        assert first.result() == second.result()
        assert first.result()["candidate"] == candidate
    isolated.assert_called_once()


@pytest.mark.parametrize("first_ai", [True, False])
def test_restore_then_apply_other_proposal(isolated, first_ai):
    made = proposal()
    first, second = (made, prepared) if first_ai else (prepared, made)
    publish(first)
    history = control.get(b + "releases", headers=hb).json()
    restore = {
        "expectedGeneration": 2,
        "targetGeneration": 1,
        "targetHash": history[-1]["specHash"],
    }
    restore_headers = {**hb, "Idempotency-Key": "restore"}
    assert control.post(b + "releases", headers=restore_headers, json=restore).status_code == 202
    assert public.get("/sites/founder-b").json()["spec"] == B["current"]

    def reapply(p, key):
        body = {k: p[k] for k in ("proposalId", "candidateHash", "baseRelease")}
        return control.post(
            b + "releases", headers={**hb, "Idempotency-Key": key}, json=body
        )

    assert reapply(made, "stale-ai").status_code == 409
    assert reapply(prepared, "stale-prepared").status_code == 409
    assert proposal() == {**made, "baseRelease": "v3"}
    assert reapply({**second, "baseRelease": "v3"}, "reapply").status_code == 202
    page = public.get("/sites/founder-b").json()
    assert page["releaseId"] == "v4" and page["spec"] == second["candidate"]
    assert proposal() == {**second, "baseRelease": "v3"}
    isolated.assert_called_once()


def test_publish_ai(isolated):
    # P5 AI 시안을 공개한 뒤에도 적용한 시안을 그대로 조회한다.
    p = proposal()
    assert p["candidate"] == candidate
    publish(p)
    assert proposal() == p
    isolated.assert_called_once()


@pytest.mark.parametrize("changes", [
    {"candidateHash": "0" * 64},
    {"candidateHash": prepared["candidateHash"]},
    {"proposalId": prepared["proposalId"]},
    {"baseRelease": "v2"},
    {"proposalId": "ai-never-stored"},
])
def test_reject_mismatch(changes):
    # P6 승인 정보가 맞지 않으면 게시를 거절하고 공개본을 유지한다.
    p = proposal()
    assert p["prepared"] is False
    assert release(p, **changes).status_code == 409
    page = public.get("/sites/founder-b").json()
    assert page["releaseId"] == "v1" and page["spec"] == B["current"]


def test_publish_prepared_over_ai(isolated):
    # P7 AI 시안이 있어도 준비된 시안을 적용하면 그 시안이 우선한다.
    assert proposal()["candidate"] == candidate
    publish(prepared)
    assert proposal() == prepared
    isolated.assert_called_once()


def test_already_applied(isolated):
    # P8 준비된 시안을 먼저 적용했으면 새로 분석하지 않는다.
    publish(prepared)
    assert proposal() == prepared
    isolated.assert_not_called()


def test_daily_limit(monkeypatch, isolated):
    # P9 한도가 0이면 준비된 시안을 쓰고 허용된 분석만 한 건 차감한다.
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "0")
    assert proposal() == prepared
    isolated.assert_not_called()
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    assert proposal()["candidate"] == candidate
    isolated.assert_called_once()
    with db() as c:
        assert c.execute(
            "SELECT data FROM records WHERE site=? AND kind='daily-job-count'",
            (B["siteId"],),
        ).fetchall() == [("1",)]


def test_access(isolated):
    # P10 소유자와 보고서를 확인한 뒤에만 분석한다.
    assert control.get(path, headers={"Authorization": "Bearer dev-a"}).status_code == 403
    assert control.get(path).status_code == 401
    assert control.get(b + "reports/unknown/proposal", headers=hb).status_code == 404
    isolated.assert_not_called()


def test_before_history(isolated):
    # P11 이력을 남기기 전에 시안을 적용한 DB에서도 적용한 시안을 보여준다.
    with db() as c:
        put(c, "founder-b", "active", "current", dict(releaseId="v2", spec=B["candidate"]))
    assert proposal() == prepared
    isolated.assert_not_called()


def test_reject_changed_page():
    # P12 저장된 시안의 내용이 승인한 해시와 다르면 게시하지 않는다.
    p = proposal()
    changed = deepcopy(p["candidate"])
    changed["blocks"][0]["text"] = "승인하지 않은 제목"
    with db() as c:
        put(c, "founder-b", "proposal", "report-b-01", {**p, "candidate": changed})
    assert release(p).status_code == 409
    page = public.get("/sites/founder-b").json()
    assert page["releaseId"] == "v1" and page["spec"] == B["current"]


def test_applied_while_analyzing(isolated):
    # P13 분석하는 동안 준비된 시안을 적용했으면 첫 응답부터 적용한 시안이다.
    def analyze(*args, **kwargs):
        publish(prepared)
        return isolated.return_value

    isolated.side_effect = analyze
    assert proposal() == prepared
    assert proposal() == prepared
    isolated.assert_called_once()


def test_concurrent_failure(isolated):
    # P14 기다리던 조회는 실패한 분석을 다시 하지 않고, 그 뒤의 새 조회가 다시 한다.
    entered, unblock = Event(), Event()

    def analyze(*args, **kwargs):
        entered.set()
        assert unblock.wait(5)
        raise GenerationTimeout("slow")

    isolated.side_effect = analyze
    with ThreadPoolExecutor(3) as pool:
        first = pool.submit(proposal)
        assert entered.wait(2)
        others = [pool.submit(proposal) for _ in range(2)]
        unblock.wait(0.5)
        unblock.set()
        assert first.result() == prepared
        assert [x.result() for x in others] == [prepared] * 2
    isolated.assert_called_once()
    isolated.side_effect = None
    assert proposal()["candidate"] == candidate


@pytest.mark.parametrize("ai_made", [True, False])
def test_applied_then_restored(ai_made, isolated):
    # P15 V1으로 복원해도 마지막에 적용한 시안을 보여주고 새로 분석하지 않는다.
    p = proposal() if ai_made else prepared
    publish(p)
    calls = isolated.call_count
    response = control.post(
        b + "releases", headers={**hb, "Idempotency-Key": "restore"},
        json=dict(expectedGeneration=2, targetGeneration=1, targetHash=digest(B["current"])),
    )
    assert response.status_code == 202
    assert public.get("/sites/founder-b").json()["spec"] == B["current"]
    assert proposal() == {**p, "baseRelease": "v3"}
    assert isolated.call_count == calls


@pytest.mark.parametrize("restore_candidate", [False, True])
def test_ai_version_after_reapply_or_restore(isolated, monkeypatch, restore_candidate):
    # Restoring V2 and applying again after restoring V1 both produce V4.
    made = proposal()
    publish(made)

    def restore(generation, target, spec):
        result = control.post(
            b + "releases", headers={**hb, "Idempotency-Key": f"restore-{generation}"},
            json=dict(expectedGeneration=generation, targetGeneration=target, targetHash=digest(spec)),
        )
        assert result.status_code == 202

    restore(2, 1, B["current"])
    if restore_candidate:
        restore(3, 2, candidate)
    else:
        fresh = proposal()
        body = {k: fresh[k] for k in ("proposalId", "baseRelease", "candidateHash")}
        response = control.post(b + "releases", headers={**hb, "Idempotency-Key": "reapply"}, json=body)
        assert response.status_code == 202
    live = public.get("/sites/founder-b").json()
    assert live["releaseId"] == "v4" and live["spec"] == made["candidate"]
    for mode in ("openai", "mock"):
        monkeypatch.setenv("GRIGO_AI_MODE", mode)
        assert proposal() == {**made, "baseRelease": "v3"}
    report = control.get(b + "report", headers=hb).json()
    assert report["baseRelease"] == "v3"
    assert release(made, baseRelease="v3").status_code == 409
    isolated.assert_called_once()


def test_legacy_comparison_before_history_and_after_restore(isolated):
    # A cached analysis of the modern page must never replace a legacy offer.
    modern = {**prepared, "prepared": False, "proposalId": "ai-other",
              "candidate": candidate, "candidateHash": digest(candidate)}
    legacy = json.loads((ROOT / "fixtures/legacy-b.json").read_text(encoding="utf8"))
    with db() as c:
        put(c, B["siteId"], "proposal", B["reportId"], modern)
        put(
            c, B["siteId"], "active", "current",
            dict(siteId=B["siteId"], releaseId="v2", spec=legacy["v2"]),
        )
    original = proposal()
    assert original["current"] == legacy["v1"] and original["candidate"] == legacy["v2"]
    assert original["proposalId"] != modern["proposalId"]
    assert original["baseRelease"] == "v1"
    restored = control.post(
        b + "releases", headers={**hb, "Idempotency-Key": "restore-legacy"},
        json=dict(expectedGeneration=2, targetGeneration=1, targetHash=digest(legacy["v1"])),
    )
    assert restored.status_code == 202
    assert proposal() == {**original, "baseRelease": "v3"}
    assert release(modern, baseRelease="v3").status_code == 409
    isolated.assert_not_called()


def test_empty_recommendation_balance_does_not_spend_daily_quota(monkeypatch, isolated):
    from packages import credits

    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    site = B["siteId"]
    with db() as c:
        credits.grant(c, site, "first", "recommend", 1)
        credits.reserve(c, site, "used", "recommend")
        credits.settle(c, site, "used", True)
    assert proposal() == prepared
    isolated.assert_not_called()
    with db() as c:
        credits.grant(c, site, "second", "recommend", 1)
    assert proposal()["candidate"] == candidate
    isolated.assert_called_once()


@pytest.mark.parametrize("read_first", [True, False])
def test_interrupted_recommendation_recovers_once(monkeypatch, isolated, read_first):
    from packages import credits

    site = B["siteId"]
    with db() as c:
        credits.grant(c, site, "one", "recommend", 1)
        credits.reserve(c, site, "lost", "recommend")
        if read_first:
            # Simulate an unindexed reservation created by the previous version.
            c.execute(
                "DELETE FROM records WHERE site=? AND kind=? AND id=?",
                (site, "credits", "pending-recommendations"),
            )

    def balance():
        return control.get(b + "credits", headers=hb).json()["remaining"]["recommend"]

    assert balance() == 0
    now = credits.time.time()
    monkeypatch.setattr(credits.time, "time", lambda: now + 120)
    if read_first:
        assert balance() == balance() == 1
    assert proposal()["candidate"] == candidate
    assert balance() == 0
    with db() as c:
        history = credits.summary(c, site)["history"]
        assert [row["saved"] for row in history] == [True, False]


def test_late_recommendation_cannot_publish_refunded_result(monkeypatch, isolated):
    from packages import credits

    def delayed(*args, **kwargs):
        now = credits.time.time()
        monkeypatch.setattr(credits.time, "time", lambda: now + 120)
        control.get(b + "credits", headers=hb).raise_for_status()
        return dict(ai, spec=candidate)

    isolated.side_effect = delayed
    assert proposal() == prepared
    assert proposal() == prepared
    assert isolated.call_count == 2
