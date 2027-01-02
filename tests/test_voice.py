"""Tests for #191 voice module (surveys & reviews creation, submission, redaction, B12 summary)."""

import copy
import json
import logging

import pytest
from fastapi.testclient import TestClient

from packages import customers, domains, modules
from packages.local import db, put
from packages.sitespec import A

SITE_A = "founder-a"
SITE_B = "founder-b"
AUTH_A = {"Authorization": "Bearer dev-a"}
AUTH_B = {"Authorization": "Bearer dev-b"}

# Two distinct industries in test fixtures (never hardcoded in shared code).
CONFIG_CRAFT = {
    "review": {
        "enabled": True,
        "prompt": "도예 원데이 클래스는 어떠셨나요?",
        "tags": ["친절한 안내", "쾌적한 작업실", "재방문 의사"],
        "requireComment": True,
    },
    "survey": {
        "enabled": True,
        "title": "수강 후 만족도 설문",
        "questions": [
            {"id": "overall", "type": "rating", "label": "전반적인 만족도", "required": True},
            {
                "id": "channel",
                "type": "choice",
                "label": "방문 경로",
                "required": True,
                "options": ["검색", "지인 추천", "SNS"],
            },
            {"id": "memo", "type": "long", "label": "개선 의견", "required": False},
        ],
    },
    "consentPurpose": "서비스 품질 개선과 안내를 위해 의견을 수집합니다.",
}

CONFIG_FITNESS = {
    "review": {
        "enabled": True,
        "prompt": "필라테스 체험 수업 후기를 남겨 주세요.",
        "tags": ["체계적인 코칭", "시설 청결"],
        "requireComment": False,
    },
    "survey": {"enabled": False, "title": "", "questions": []},
    "consentPurpose": "수업 운영 개선을 위해 후기를 수집합니다.",
}


@pytest.fixture
def clients(tmp_path, monkeypatch):
    import main as control_main
    import runtime as runtime_main

    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.delenv("GRIGO_AUTH_MODE", raising=False)
    monkeypatch.delenv("GRIGO_FOUNDER_AUTH_MODE", raising=False)
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    monkeypatch.setattr(modules, "RECENT", {})
    with db() as conn:
        put(conn, SITE_A, "active", "current", {"releaseId": "rel-1", "spec": A["spec"]})
        put(conn, SITE_B, "active", "current", {"releaseId": "rel-b1", "spec": A["spec"]})
    return TestClient(control_main.app), TestClient(runtime_main.app)


def test_config_creation_validation_and_open_guard(clients):
    control, runtime = clients

    # Initial state: not configured, closed.
    r = control.get(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A)
    assert r.status_code == 200
    assert r.json() == {"open": False, "voiceVersion": None, "config": None}

    # Cannot open before saving config.
    r = control.post(f"/v1/sites/{SITE_A}/voice/open", headers=AUTH_A, json={"open": True})
    assert r.status_code == 409
    assert r.json()["detail"] == "VOICE_NOT_CONFIGURED"

    # Reject sensitive personal information labels (including spaced variants).
    for label in ("주민등록번호", "비밀 번호", "카드 번호", "외국인 등록 번호"):
        bad = {
            **CONFIG_CRAFT,
            "survey": {
                "enabled": True,
                "title": "설문",
                "questions": [{"id": "ssn", "type": "text", "label": label, "required": True}],
            },
        }
        assert control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=bad).status_code == 422

    # Reject disabling both review and survey.
    empty = {
        "review": {"enabled": False, "prompt": "", "tags": [], "requireComment": False},
        "survey": {"enabled": False, "title": "", "questions": []},
        "consentPurpose": "개선 목적",
    }
    assert control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=empty).status_code == 422

    # Reject sensitive personal information in prompt, title, and reserved question id 'consent'.
    assert (
        control.post(
            f"/v1/sites/{SITE_A}/voice",
            headers=AUTH_A,
            json={**CONFIG_CRAFT, "review": {**CONFIG_CRAFT["review"], "prompt": "주민등록번호를 남겨 주세요"}},
        ).status_code
        == 422
    )
    assert (
        control.post(
            f"/v1/sites/{SITE_A}/voice",
            headers=AUTH_A,
            json={**CONFIG_CRAFT, "review": {**CONFIG_CRAFT["review"], "prompt": "<b>안내</b>"}},
        ).status_code
        == 422
    )
    assert (
        control.post(
            f"/v1/sites/{SITE_A}/voice",
            headers=AUTH_A,
            json={
                **CONFIG_CRAFT,
                "survey": {
                    "enabled": True,
                    "title": "설문",
                    "questions": [{"id": "consent", "type": "text", "label": "동의 여부", "required": True}],
                },
            },
        ).status_code
        == 422
    )

    # Normal non-sensitive phrases containing '여권', '운전면허', '주민등록증', or '참여 권유' must be allowed.
    for normal_cfg in (
        {
            **CONFIG_CRAFT,
            "review": {**CONFIG_CRAFT["review"], "prompt": "여권 사진 촬영은 어떠셨나요?"},
        },
        {
            **CONFIG_CRAFT,
            "review": {**CONFIG_CRAFT["review"], "prompt": "주민등록증 사진 촬영은 어떠셨나요?"},
        },
        {
            **CONFIG_CRAFT,
            "survey": {
                "enabled": True,
                "title": "운전면허 수업 만족도",
                "questions": [
                    {"id": "recommend", "type": "rating", "label": "친구에게 참여 권유 의향", "required": True},
                ],
            },
        },
    ):
        assert control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=normal_cfg).status_code == 200

    # Save valid config (industry 1: craft workshop) and open.
    saved = control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=CONFIG_CRAFT)
    assert saved.status_code == 200
    version = saved.json()["voiceVersion"]
    assert version and saved.json()["open"] is False

    # Still closed for visitors until explicitly opened.
    offered = runtime.get(f"/sites/{SITE_A}/voice")
    assert offered.status_code == 200
    assert offered.json()["open"] is False

    opened = control.post(f"/v1/sites/{SITE_A}/voice/open", headers=AUTH_A, json={"open": True})
    assert opened.status_code == 200 and opened.json() == {"open": True}

    offered = runtime.get(f"/sites/{SITE_A}/voice")
    assert offered.status_code == 200
    assert offered.json()["open"] is True
    assert offered.json()["voiceVersion"] == version

    # Cross-site founder access denied.
    assert control.get(f"/v1/sites/{SITE_A}/voice", headers=AUTH_B).status_code == 403


def test_anonymous_review_idempotency_redaction_logging_and_b12_summary(clients, caplog):
    control, runtime = clients
    saved = control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=CONFIG_CRAFT).json()
    version = saved["voiceVersion"]
    control.post(f"/v1/sites/{SITE_A}/voice/open", headers=AUTH_A, json={"open": True})

    raw_phone = "010-9876-5432"
    raw_email = "visitor@example.com"
    body = {
        "kind": "review",
        "voiceVersion": version,
        "rating": 4,
        "comment": f"물레 체험이 좋았어요. 영수증은 {raw_phone} / {raw_email} 으로 보내주세요.",
        "tags": ["친절한 안내"],
        "consent": True,
    }
    with caplog.at_level(logging.INFO):
        first = runtime.post(
            f"/sites/{SITE_A}/voice/entries",
            headers={"Idempotency-Key": "req-review-1"},
            json=body,
        )
    assert first.status_code == 201
    accepted = first.json()
    assert accepted["kind"] == "review"
    assert accepted["releaseId"] == "rel-1"
    assert accepted["refinementStatus"] == "ready"

    # Raw text / PII must never appear in operational logs.
    log_text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert raw_phone not in log_text
    assert raw_email not in log_text
    assert "물레 체험" not in log_text
    assert accepted["entryId"] in log_text

    # Reusing same Idempotency-Key with different payload -> 409.
    conflict = runtime.post(
        f"/sites/{SITE_A}/voice/entries",
        headers={"Idempotency-Key": "req-review-1"},
        json={**body, "rating": 2},
    )
    assert conflict.status_code == 409

    # Even after closing voice, exact retry returns the original entryId.
    control.post(f"/v1/sites/{SITE_A}/voice/open", headers=AUTH_A, json={"open": False})
    retry = runtime.post(
        f"/sites/{SITE_A}/voice/entries",
        headers={"Idempotency-Key": "req-review-1"},
        json=body,
    )
    assert retry.status_code == 201
    assert retry.json()["entryId"] == accepted["entryId"]

    # New submission while closed -> 403.
    closed_new = runtime.post(
        f"/sites/{SITE_A}/voice/entries",
        headers={"Idempotency-Key": "req-review-2"},
        json=body,
    )
    assert closed_new.status_code == 403

    # Founder lists entries: same entryId matches raw payload and redacted refinement.
    listed = control.get(f"/v1/sites/{SITE_A}/voice/entries", headers=AUTH_A).json()
    assert len(listed["items"]) == 1
    item = listed["items"][0]
    assert item["entryId"] == accepted["entryId"]
    assert item["memberId"] is None
    assert item["moderation"] == "pending"
    assert raw_phone in item["payload"]["comment"]
    assert item["refinement"]["piiMasked"] is True
    assert raw_phone not in item["refinement"]["redactedSummary"]
    assert raw_email not in item["refinement"]["redactedSummary"]
    assert "[연락처]" in item["refinement"]["redactedSummary"]
    assert "[이메일]" in item["refinement"]["redactedSummary"]

    # B12: Pending entries are NOT included in approved summary.
    before_summary = control.get(f"/v1/sites/{SITE_A}/voice/summary", headers=AUTH_A).json()
    assert before_summary["pendingCount"] == 1
    assert before_summary["approvedCount"] == 0
    assert before_summary["reviews"]["count"] == 0

    # Approve entry -> appears in B12 de-identified summary without raw PII.
    approved = control.post(
        f"/v1/sites/{SITE_A}/voice/entries/{accepted['entryId']}",
        headers=AUTH_A,
        json={"moderation": "approved"},
    )
    assert approved.status_code == 200
    assert approved.json()["moderation"] == "approved"

    after_summary = control.get(
        f"/v1/sites/{SITE_A}/voice/summary?releaseId=rel-1", headers=AUTH_A
    ).json()
    assert after_summary["approvedCount"] == 1
    assert after_summary["reviews"]["count"] == 1
    assert after_summary["reviews"]["averageRating"] == 4.0
    assert after_summary["reviews"]["tagCounts"] == {"친절한 안내": 1}
    assert "redactedHighlights" not in after_summary["reviews"]
    assert "물레 체험" not in str(after_summary)
    assert raw_phone not in str(after_summary)
    assert raw_email not in str(after_summary)

    # Hidden entries are excluded again.
    control.post(
        f"/v1/sites/{SITE_A}/voice/entries/{accepted['entryId']}",
        headers=AUTH_A,
        json={"moderation": "hidden"},
    )
    hidden_summary = control.get(f"/v1/sites/{SITE_A}/voice/summary", headers=AUTH_A).json()
    assert hidden_summary["approvedCount"] == 0
    assert hidden_summary["hiddenCount"] == 1


def test_survey_optional_login_version_conflict_and_second_industry(clients):
    control, runtime = clients
    # Industry 1 (craft): survey with optional login attached.
    saved = control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=CONFIG_CRAFT).json()
    version = saved["voiceVersion"]
    control.post(f"/v1/sites/{SITE_A}/voice/open", headers=AUTH_A, json={"open": True})

    # Enable visitor login on SITE_A and sign in via mock OAuth.
    with db() as conn:
        customers.set_open(conn, SITE_A, True)
    runtime.get(f"/auth/google/start?site={SITE_A}", follow_redirects=True)

    # Missing required question -> 422 with field errors.
    bad = runtime.post(
        f"/sites/{SITE_A}/voice/entries",
        headers={"Idempotency-Key": "req-survey-bad"},
        json={"kind": "survey", "voiceVersion": version, "answers": {}, "consent": True},
    )
    assert bad.status_code == 422
    assert "overall" in bad.json()["detail"]["fields"]
    assert "channel" in bad.json()["detail"]["fields"]

    ok = runtime.post(
        f"/sites/{SITE_A}/voice/entries",
        headers={"Idempotency-Key": "req-survey-1"},
        json={
            "kind": "survey",
            "voiceVersion": version,
            "answers": {"overall": 5, "channel": "지인 추천", "memo": "https://example.org 참고했어요"},
            "consent": True,
        },
    )
    assert ok.status_code == 201
    entry_id = ok.json()["entryId"]

    listed = control.get(f"/v1/sites/{SITE_A}/voice/entries?kind=survey", headers=AUTH_A).json()
    assert listed["items"][0]["entryId"] == entry_id
    assert listed["items"][0]["memberId"] == "mock-google"
    assert "[링크]" in listed["items"][0]["refinement"]["redactedSummary"]

    # Update config (industry 2: fitness) -> old version rejected with 409 VOICE_CHANGED.
    control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=CONFIG_FITNESS)
    stale = runtime.post(
        f"/sites/{SITE_A}/voice/entries",
        headers={"Idempotency-Key": "req-stale"},
        json={"kind": "review", "voiceVersion": version, "rating": 5, "comment": "좋아요", "consent": True},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"] == "VOICE_CHANGED"

    # Second industry (fitness) with survey disabled -> survey submission 403, review 201.
    v2 = control.get(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A).json()["voiceVersion"]
    assert (
        runtime.post(
            f"/sites/{SITE_A}/voice/entries",
            headers={"Idempotency-Key": "req-fit-survey"},
            json={"kind": "survey", "voiceVersion": v2, "answers": {}, "consent": True},
        ).status_code
        == 403
    )
    fit_ok = runtime.post(
        f"/sites/{SITE_A}/voice/entries",
        headers={"Idempotency-Key": "req-fit-review"},
        json={"kind": "review", "voiceVersion": v2, "rating": 5, "tags": ["체계적인 코칭"], "consent": True},
    )
    assert fit_ok.status_code == 201


def test_static_cors_reuses_forms_origin_check(clients):
    control, runtime = clients
    saved = control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=CONFIG_FITNESS).json()
    control.post(f"/v1/sites/{SITE_A}/voice/open", headers=AUTH_A, json={"open": True})
    with db() as conn:
        domains.bind(conn, SITE_A, ["craft-demo"])

    # Registered *.grigo.site origin gets credential-free CORS on preflight, GET /voice, and POST /voice/entries.
    preflight = runtime.options(
        f"/sites/{SITE_A}/voice/entries",
        headers={"Origin": "https://craft-demo.grigo.site"},
    )
    assert preflight.status_code == 204
    assert preflight.headers.get("access-control-allow-origin") == "https://craft-demo.grigo.site"
    assert "access-control-allow-credentials" not in preflight.headers

    get_voice = runtime.get(
        f"/sites/{SITE_A}/voice",
        headers={"Origin": "https://craft-demo.grigo.site"},
    )
    assert get_voice.status_code == 200
    assert get_voice.headers.get("access-control-allow-origin") == "https://craft-demo.grigo.site"
    assert "access-control-allow-credentials" not in get_voice.headers

    post_voice = runtime.post(
        f"/sites/{SITE_A}/voice/entries",
        headers={
            "Origin": "https://craft-demo.grigo.site",
            "Idempotency-Key": "req-static-1",
        },
        json={"kind": "review", "voiceVersion": saved["voiceVersion"], "rating": 5, "consent": True},
    )
    assert post_voice.status_code == 201
    assert post_voice.headers.get("access-control-allow-origin") == "https://craft-demo.grigo.site"

    # Unregistered origin gets no CORS header.
    other = runtime.get(
        f"/sites/{SITE_A}/voice",
        headers={"Origin": "https://other-site.grigo.site"},
    )
    assert other.headers.get("access-control-allow-origin") is None


def test_split_mode_returns_501(clients, monkeypatch):
    control, runtime = clients
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "1")
    assert control.get(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A).status_code == 501
    assert runtime.get(f"/sites/{SITE_A}/voice").status_code == 501


def test_pii_redaction_edge_formats_and_survey_version_isolation(clients):
    control, runtime = clients
    saved = control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=CONFIG_CRAFT).json()
    v1 = saved["voiceVersion"]
    control.post(f"/v1/sites/{SITE_A}/voice/open", headers=AUTH_A, json={"open": True})

    # Edge phone/card/long-digit/schemeless-domain formats must be masked; date+time must not be corrupted.
    samples = [
        ("010.1234.5678", "1234"),
        ("010)1234-5678", "5678"),
        ("010/1234/5678", "1234"),
        ("010_1234_5678", "5678"),
        ("010·1234·5678", "1234"),
        ("0507 1234 5678", "0507"),
        ("+82 10 1234 5678", "5678"),
        ("900101 1234567", "1234567"),
        ("110 123 456789", "456789"),
        ("123456 01 234567", "234567"),
        ("4000-1234-5678-9010", "4000"),
        ("12345678901234561225", "1225"),
        ("open.kakao.com/o/abcd1234", "kakao.com"),
        ("인스타instagram.com/hong", "instagram.com"),
        ("myname.tistory.com에서", "tistory.com"),
    ]
    for idx, (raw_val, forbidden_fragment) in enumerate(samples):
        if idx % 4 == 0:
            modules.RECENT.clear()
        res = runtime.post(
            f"/sites/{SITE_A}/voice/entries",
            headers={"Idempotency-Key": f"req-pii-{idx}"},
            json={
                "kind": "review",
                "voiceVersion": v1,
                "rating": 5,
                "comment": f"2026-12-25 10:30 방문, 문의 {raw_val} 입니다",
                "consent": True,
            },
        )
        assert res.status_code == 201
        eid = res.json()["entryId"]
        entry = control.post(
            f"/v1/sites/{SITE_A}/voice/entries/{eid}",
            headers=AUTH_A,
            json={"moderation": "approved"},
        ).json()
        assert entry["refinement"]["piiMasked"] is True
        assert forbidden_fragment not in entry["refinement"]["redactedSummary"]
        assert "9010" not in entry["refinement"]["redactedSummary"]
        assert "2026-12-25 10:30" in entry["refinement"]["redactedSummary"]

    # Survey v1 entry (overall = "전반적인 만족도").
    modules.RECENT.clear()
    s1 = runtime.post(
        f"/sites/{SITE_A}/voice/entries",
        headers={"Idempotency-Key": "req-s-v1"},
        json={
            "kind": "survey",
            "voiceVersion": v1,
            "answers": {"overall": 2, "channel": "검색"},
            "consent": True,
        },
    ).json()["entryId"]
    control.post(f"/v1/sites/{SITE_A}/voice/entries/{s1}", headers=AUTH_A, json={"moderation": "approved"})

    # Unrelated review tag edit keeps survey.questions unchanged -> s1 stays in default summary!
    config_tag_edit = {
        **CONFIG_CRAFT,
        "review": {**CONFIG_CRAFT["review"], "tags": [*CONFIG_CRAFT["review"]["tags"], "주차 편리"]},
    }
    v_tag = control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=config_tag_edit).json()["voiceVersion"]
    assert v_tag != v1
    after_tag_sum = control.get(f"/v1/sites/{SITE_A}/voice/summary", headers=AUTH_A).json()
    assert after_tag_sum["surveys"]["count"] == 1
    assert after_tag_sum["surveys"]["questionCounts"] == {"overall": {"2": 1}, "channel": {"검색": 1}}

    # Repurpose same question id 'overall' in v2 -> must NOT merge v1 scores into v2 summary.
    config_v2 = {
        **CONFIG_CRAFT,
        "survey": {
            "enabled": True,
            "title": "재방문 의향 설문",
            "questions": [
                {"id": "overall", "type": "rating", "label": "재방문 의향", "required": True},
            ],
        },
    }
    v2 = control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=config_v2).json()["voiceVersion"]
    assert v2 != v1

    s2 = runtime.post(
        f"/sites/{SITE_A}/voice/entries",
        headers={"Idempotency-Key": "req-s-v2"},
        json={"kind": "survey", "voiceVersion": v2, "answers": {"overall": 5}, "consent": True},
    ).json()["entryId"]
    control.post(f"/v1/sites/{SITE_A}/voice/entries/{s2}", headers=AUTH_A, json={"moderation": "approved"})

    # Listing preserves each entry's historical question label and voiceVersion.
    entries = control.get(f"/v1/sites/{SITE_A}/voice/entries?kind=survey", headers=AUTH_A).json()["items"]
    by_id = {e["entryId"]: e for e in entries}
    assert by_id[s1]["voiceVersion"] == v1
    assert by_id[s1]["surveyAnswers"][0]["label"] == "전반적인 만족도"
    assert by_id[s2]["voiceVersion"] == v2
    assert by_id[s2]["surveyAnswers"][0]["label"] == "재방문 의향"

    # Default summary isolates current surveyVersion (v2); explicit voiceVersion=v1 scopes counts & aggregates to v1.
    cur_sum = control.get(f"/v1/sites/{SITE_A}/voice/summary", headers=AUTH_A).json()
    assert cur_sum["voiceVersion"] is None
    assert cur_sum["surveyVersion"] is not None
    assert cur_sum["surveys"]["count"] == 1
    assert cur_sum["surveys"]["questionCounts"] == {"overall": {"5": 1}}

    old_sum = control.get(f"/v1/sites/{SITE_A}/voice/summary?voiceVersion={v1}", headers=AUTH_A).json()
    assert old_sum["voiceVersion"] == v1
    assert old_sum["approvedCount"] == 16  # 15 reviews + 1 survey in v1 only (v2 excluded)
    assert old_sum["surveys"]["count"] == 1
    assert old_sum["surveys"]["questionCounts"] == {"overall": {"2": 1}, "channel": {"검색": 1}}

    # Disabling survey with empty questions must NOT merge v1+v2 survey counts and must hide draft questions from visitors.
    draft_hidden_cfg = {
        **CONFIG_FITNESS,
        "survey": {
            "enabled": False,
            "title": "작성 중인 비공개 설문",
            "questions": [{"id": "secret_q", "type": "text", "label": "비공개 초안 문항", "required": False}],
        },
    }
    control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=draft_hidden_cfg)
    offered = runtime.get(f"/sites/{SITE_A}/voice").json()
    assert offered["open"] is True
    assert offered["config"]["survey"] == {"enabled": False, "title": "", "questions": []}

    control.post(f"/v1/sites/{SITE_A}/voice", headers=AUTH_A, json=CONFIG_FITNESS)
    no_survey_sum = control.get(f"/v1/sites/{SITE_A}/voice/summary", headers=AUTH_A).json()
    assert no_survey_sum["surveyVersion"] is None
    assert no_survey_sum["surveys"]["count"] == 0
    assert no_survey_sum["surveys"]["questionCounts"] == {}


@pytest.fixture
def model(monkeypatch):
    """The replies of a fake model, and what it was sent."""
    from workers.ai import provider

    replies, seen = [], []

    def call(rules, parts, seconds, used):
        provider.sending(used, "fake")  # leaves the token log line of a real call
        seen.append(parts)
        text = json.dumps(replies.pop(0), ensure_ascii=False)
        return json.dumps({"stopReason": "end_turn", "output": {"message": {"content": [{"text": text}]}}}).encode()

    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setattr(provider, "openai", lambda tokens: call)
    return replies, seen


def propose(control, request="방문자 의견을 받고 싶어요", site=SITE_A, headers=AUTH_A, **extra):
    body = {"request": request, "spec": A["spec"], **extra}
    return control.post(f"/v1/sites/{site}/voice/proposal", headers=headers, json=body)


def labelled(label):
    config = copy.deepcopy(CONFIG_CRAFT)
    config["survey"]["questions"][0]["label"] = label
    return {"config": config, "reason": None}


@pytest.mark.parametrize("saved, drafted", [(CONFIG_CRAFT, CONFIG_FITNESS), (CONFIG_FITNESS, CONFIG_CRAFT)])
def test_ai_proposes_a_setup_and_changes_nothing(clients, model, caplog, saved, drafted):
    control, runtime = clients
    replies, seen = model
    path = f"/v1/sites/{SITE_A}/voice"
    version = control.post(path, headers=AUTH_A, json=saved).json()["voiceVersion"]
    control.post(path + "/open", headers=AUTH_A, json={"open": True})
    review = {"kind": "review", "voiceVersion": version, "rating": 4, "comment": "방문자가 남긴 글", "consent": True}
    sent = runtime.post(f"/sites/{SITE_A}/voice/entries", headers={"Idempotency-Key": "k1"}, json=review)
    assert sent.status_code == 201
    before = control.get(path, headers=AUTH_A).json()

    replies.append({"config": drafted, "reason": None})
    with caplog.at_level(logging.INFO):
        result = propose(control, "방문자 의견을 새로 받고 싶어요", config=saved)
    assert result.status_code == 200 and result.json() == {"config": drafted}
    message = json.loads(seen[0][0])
    assert message["request"] == "방문자 의견을 새로 받고 싶어요" and message["config"] == saved
    assert A["spec"]["blocks"][0]["text"] in message["page"]
    assert "방문자가 남긴 글" not in str(seen)
    assert "kind=voice" in caplog.text and "방문자 의견을 새로 받고 싶어요" not in caplog.text
    assert control.get(path, headers=AUTH_A).json() == before


@pytest.mark.parametrize("label, hint", [
    ("주민등록번호", "sensitive"), ("주민 등록 번호", "sensitive"), ("97% 만족했나요?", "97"),
])
def test_ai_setup_is_checked_and_asked_again_once(clients, model, caplog, label, hint):
    control, _ = clients
    replies, seen = model
    bad = labelled(label)
    replies.extend([bad, bad])
    with caplog.at_level(logging.INFO):
        assert propose(control).status_code == 502
    assert len(seen) == 2 and hint in seen[1][-1]
    assert "result=invalid" in caplog.text and "방문자 의견을 받고 싶어요" not in caplog.text
    replies.extend([bad, {"config": CONFIG_CRAFT, "reason": None}])
    assert propose(control).json() == {"config": CONFIG_CRAFT}


@pytest.mark.parametrize("request_text, options", [
    ("연령대도 물어봐줘", ["10대", "20대", "30대 이상"]),
    ("몇 번 왔는지도 물어봐줘", ["1회", "2~3회", "4회 이상"]),
])
def test_ai_setup_may_offer_ranges_to_choose_from(clients, model, request_text, options):
    control, _ = clients
    replies, _ = model
    config = copy.deepcopy(CONFIG_CRAFT)
    config["survey"]["questions"][1]["options"] = options
    replies.append({"config": config, "reason": None})
    assert propose(control, request_text).json() == {"config": config}


def test_ai_setup_may_be_refused_with_a_reason_and_numbers_come_from_the_request(clients, model):
    control, _ = clients
    replies, _ = model
    for empty in (None, "  "):
        replies.extend([{"config": None, "reason": empty}, {"config": None, "reason": "결제는 받을 수 없어요."}])
        assert propose(control).json() == {"reason": "결제는 받을 수 없어요."}
        replies.clear()
    # A part that is off is checked too: the founder may turn it on later.
    hidden = copy.deepcopy(CONFIG_FITNESS)
    hidden["survey"]["title"] = "97기 설문"
    replies.extend([{"config": hidden, "reason": None}] * 2)
    assert propose(control).status_code == 502
    replies.append({"config": hidden, "reason": None})
    assert propose(control, "97기 설문을 준비해줘").json() == {"config": hidden}
    replies.append({"config": hidden, "reason": None})
    assert propose(control, config=hidden).status_code == 200
    # A number in a question id is not a fact.
    numbered = copy.deepcopy(CONFIG_CRAFT)
    numbered["survey"]["questions"][0]["id"] = "q97"
    replies.extend([{"config": hidden, "reason": None}] * 2)
    assert propose(control, config=numbered).status_code == 502


def test_setup_proposals_share_the_daily_limit_of_forms(clients, monkeypatch):
    from packages.voice import VoiceConfig
    from workers.ai.voice import SAMPLE

    control, _ = clients
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    assert VoiceConfig.model_validate(SAMPLE).model_dump(exclude_none=True) == SAMPLE
    assert propose(control).json() == {"config": SAMPLE}
    body = {"request": "문의를 받고 싶어요", "spec": A["spec"]}
    assert control.post(f"/v1/sites/{SITE_A}/forms/proposal", headers=AUTH_A, json=body).status_code == 429
    assert propose(control).status_code == 429


def test_setup_proposal_refusals(clients, monkeypatch):
    control, _ = clients
    assert propose(control, "mock:fail").status_code == 502
    assert propose(control, headers=AUTH_B).status_code == 403
    assert propose(control, site=SITE_B, headers=AUTH_B).status_code == 403
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    assert propose(control).status_code == 502
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "1")
    assert propose(control).status_code == 501
