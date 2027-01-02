"""Tests for #193 external creator submissions, versioned review, reports, suspension, and appeals."""

from time import time

import pytest
from fastapi import Header, HTTPException
from fastapi.testclient import TestClient
from main import app

from packages.admin_login import Operator, operator
from packages.login import Founder, digest, login_store


def founder_client(user_id: str) -> TestClient:
    with login_store() as c:
        profile = Founder(userId=user_id, provider="google", name=None, profileImageUrl=None)
        c.execute(
            "INSERT INTO logins VALUES ('studio','session',?,?,?,?)",
            (digest("oauth:" + user_id), "google", profile.model_dump_json(), int(time()) + 600),
        )
    client = TestClient(app)
    client.cookies.set("grigo_founder", user_id)
    return client


def admin_client(user_id: str, role: str = "admin") -> TestClient:
    client = TestClient(app)
    client.headers.update({"X-Test-Admin-User": user_id, "X-Test-Admin-Role": role})
    return client


# Two distinct industries in test fixtures (never hardcoded in shared code).
CRAFT_SPEC = {
    "schemaVersion": 1,
    "pageType": "landing",
    "siteName": "도예 공방 템플릿",
    "blocks": [
        {"id": "hero", "type": "heading", "text": "흙으로 빚는 나만의 그릇"},
        {"id": "intro", "type": "text", "text": "원데이 클래스와 정규반 일정을 안내합니다."},
        {"id": "contact", "type": "card", "text": "오시는 길과 예약 안내를 확인하세요."},
    ],
}

CRAFT_SUBMISSION = {
    "kind": "template",
    "title": "도예 공방 소개 템플릿",
    "description": "원데이 클래스와 작품 전시를 소개하는 공방용 템플릿입니다.",
    "author": "공방스튜디오",
    "source": "직접 제작 (https://example.org/craft-template)",
    "license": "CC-BY-4.0",
    "price": 0,
    "spec": CRAFT_SPEC,
}

FITNESS_PROMPT = {
    "kind": "prompt",
    "title": "필라테스 체험 수업 안내 프롬프트",
    "description": "소그룹 체험 수업과 강사 소개를 구성하는 제작 프롬프트입니다.",
    "author": "운동콘텐츠랩",
    "source": "직접 작성한 프롬프트 초안",
    "license": "GRiGO 자유 이용",
    "price": 1,
    "content": "{스튜디오 이름}의 체험 수업과 강사 경력을 소개하는 웹사이트를 만들어 주세요.",
}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_FOUNDER_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_MARKET_TRIAL_CREDITS", "5")
    monkeypatch.setenv("GRIGO_AI_CREDIT_PRICE", "0")
    monkeypatch.delenv("GRIGO_TEAM_USER_IDS", raising=False)

    def _test_operator(
        x_test_admin_user: str | None = Header(None),
        x_test_admin_role: str | None = Header(None),
    ) -> Operator:
        if not x_test_admin_user or x_test_admin_role not in ("admin", "viewer"):
            raise HTTPException(401, "Login required")
        return Operator(userId=x_test_admin_user, role=x_test_admin_role)

    app.dependency_overrides[operator] = _test_operator
    try:
        yield
    finally:
        app.dependency_overrides.pop(operator, None)


def test_script_blocking_and_source_license_validation():
    creator = founder_client("creator-1")

    # Reserved official team name blocked.
    assert (
        creator.post(
            "/v1/marketplace/creator/submissions",
            headers={"Idempotency-Key": "bad-author"},
            json={**CRAFT_SUBMISSION, "author": "GRiGO 팀"},
        ).status_code
        == 422
    )

    # Arbitrary scripts & active HTML blocked in prompt content and template spec.
    for malicious in (
        "<script>alert(1)</script>",
        "javascript:alert(1)",
        "data:text/html,<h1>x</h1>",
        "click onerror=alert(1)",
        "eval('1+1')",
        "document.cookie",
    ):
        assert (
            creator.post(
                "/v1/marketplace/creator/submissions",
                headers={"Idempotency-Key": f"bad-{malicious[:8]}"},
                json={**FITNESS_PROMPT, "content": f"안내 {malicious}"},
            ).status_code
            == 422
        )

    bad_spec = {
        **CRAFT_SPEC,
        "blocks": [
            {"id": "hero", "type": "heading", "text": "정상 제목"},
            {"id": "intro", "type": "text", "text": "링크 javascript:void(0) 클릭"},
        ],
    }
    assert (
        creator.post(
            "/v1/marketplace/creator/submissions",
            headers={"Idempotency-Key": "bad-spec"},
            json={**CRAFT_SUBMISSION, "spec": bad_spec},
        ).status_code
        == 422
    )


def test_self_approval_blocked_version_rereview_and_catalog_publish():
    creator = founder_client("creator-1")
    buyer = founder_client("buyer-1")
    # Operator with same userId as creator must be blocked from self-approving.
    self_admin = admin_client("creator-1", role="admin")
    viewer = admin_client("ops-viewer", role="viewer")
    reviewer = admin_client("ops-reviewer", role="admin")

    created = creator.post(
        "/v1/marketplace/creator/submissions",
        headers={"Idempotency-Key": "sub-craft-1"},
        json=CRAFT_SUBMISSION,
    )
    assert created.status_code == 201
    item_id = created.json()["id"]
    assert created.json()["status"] == "pending"
    assert created.json()["source"] == CRAFT_SUBMISSION["source"]
    assert created.json()["license"] == "CC-BY-4.0"

    # Idempotent retry returns the same item.
    retry = creator.post(
        "/v1/marketplace/creator/submissions",
        headers={"Idempotency-Key": "sub-craft-1"},
        json=CRAFT_SUBMISSION,
    )
    assert retry.status_code == 201 and retry.json()["id"] == item_id

    # Pending item is NOT visible in public marketplace catalog yet.
    catalog_ids = [i["id"] for i in buyer.get("/v1/marketplace").json()["items"]]
    assert item_id not in catalog_ids

    # Viewer cannot review; creator cannot self-approve.
    assert (
        viewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/1/review",
            json={"decision": "approved"},
        ).status_code
        == 403
    )
    self_res = self_admin.post(
        f"/v1/admin/marketplace/submissions/{item_id}/versions/1/review",
        json={"decision": "approved"},
    )
    assert self_res.status_code == 403
    assert self_res.json()["detail"] == "SELF_REVIEW_FORBIDDEN"

    # Independent admin approves v1 -> appears in marketplace catalog with source & license.
    approved = reviewer.post(
        f"/v1/admin/marketplace/submissions/{item_id}/versions/1/review",
        json={"decision": "approved", "note": "출처·라이선스 확인 완료"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["publishedVersion"] == 1

    catalog = {i["id"]: i for i in buyer.get("/v1/marketplace").json()["items"]}
    assert item_id in catalog
    assert catalog[item_id]["version"] == 1
    assert catalog[item_id]["source"] == CRAFT_SUBMISSION["source"]

    # Submit v2 update -> requires re-review; v1 remains live until v2 is approved.
    v2_res = creator.post(
        f"/v1/marketplace/creator/submissions/{item_id}/versions",
        headers={"Idempotency-Key": "sub-craft-v2"},
        json={
            "title": "도예 공방 소개 템플릿 v2",
            "description": "커리큘럼 안내를 보강한 버전입니다.",
            "source": CRAFT_SUBMISSION["source"],
            "license": "CC-BY-4.0",
            "price": 0,
            "spec": CRAFT_SPEC,
        },
    )
    assert v2_res.status_code == 201
    assert v2_res.json()["currentVersion"] == 2
    assert v2_res.json()["publishedVersion"] == 1
    assert v2_res.json()["versions"][1]["status"] == "pending"

    # Still v1 in catalog while v2 is pending.
    assert {i["id"]: i for i in buyer.get("/v1/marketplace").json()["items"]}[item_id]["version"] == 1

    # Self-approval of v2 is still blocked.
    assert (
        self_admin.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/2/review",
            json={"decision": "approved"},
        ).status_code
        == 403
    )

    # Reviewer approves v2 -> catalog switches to v2.
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/2/review",
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    assert {i["id"]: i for i in buyer.get("/v1/marketplace").json()["items"]}[item_id]["version"] == 2


def test_report_suspension_blocks_new_downloads_and_appeal_restores():
    creator = founder_client("creator-fit")
    buyer_old = founder_client("buyer-old")
    buyer_new = founder_client("buyer-new")
    reviewer = admin_client("ops-reviewer", role="admin")

    # Submit and approve industry 2 (fitness prompt).
    item_id = creator.post(
        "/v1/marketplace/creator/submissions",
        headers={"Idempotency-Key": "sub-fit-1"},
        json=FITNESS_PROMPT,
    ).json()["id"]
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/1/review",
            json={"decision": "approved"},
        ).status_code
        == 200
    )

    # Existing buyer downloads and uses before suspension; another buyer downloads but hasn't used yet.
    used_receipt = buyer_old.post(
        f"/v1/marketplace/items/{item_id}/receive",
        headers={"Idempotency-Key": "buy-old-1"},
        json={"version": 1},
    )
    assert used_receipt.status_code == 200
    assert buyer_old.post(f"/v1/marketplace/receipts/{used_receipt.json()['id']}/use").status_code == 200

    unused_receipt = buyer_new.post(
        f"/v1/marketplace/items/{item_id}/receive",
        headers={"Idempotency-Key": "buy-new-unused"},
        json={"version": 1},
    )
    assert unused_receipt.status_code == 200

    # Report the item and resolve with suspend=True.
    rep = buyer_new.post(
        f"/v1/marketplace/items/{item_id}/report",
        headers={"Idempotency-Key": "rep-1"},
        json={"reason": "copyright", "detail": "출처 표기 확인이 필요한 문구가 포함되어 있습니다."},
    )
    assert rep.status_code == 201
    report_id = rep.json()["id"]

    reports = reviewer.get("/v1/admin/marketplace/reports?status=open").json()["items"]
    assert any(r["id"] == report_id for r in reports)

    resolved = reviewer.post(
        f"/v1/admin/marketplace/reports/{item_id}/{report_id}",
        json={"status": "resolved", "note": "저작권 소명 요청 및 임시 배포 중단", "suspend": True},
    )
    assert resolved.status_code == 200 and resolved.json()["status"] == "resolved"

    # After suspension: removed from catalog, new download blocked (409), unused receipt use blocked (409).
    assert item_id not in [i["id"] for i in buyer_new.get("/v1/marketplace").json()["items"]]
    blocked_download = founder_client("buyer-3").post(
        f"/v1/marketplace/items/{item_id}/receive",
        headers={"Idempotency-Key": "buy-3"},
        json={"version": 1},
    )
    assert blocked_download.status_code == 409
    assert blocked_download.json()["detail"] == "MARKET_ITEM_SUSPENDED"

    blocked_use = buyer_new.post(f"/v1/marketplace/receipts/{unused_receipt.json()['id']}/use")
    assert blocked_use.status_code == 409
    assert blocked_use.json()["detail"] == "MARKET_ITEM_SUSPENDED"

    # Already-used receipt remains intact for existing buyer.
    still_used = buyer_old.post(f"/v1/marketplace/receipts/{used_receipt.json()['id']}/use")
    assert still_used.status_code == 200 and still_used.json()["used"] is True

    # Non-owner cannot appeal; owner submits appeal; reviewer upholds -> restored to catalog.
    assert (
        buyer_new.post(
            f"/v1/marketplace/creator/submissions/{item_id}/appeals",
            json={"reason": "남의 작품 이의 제기 시도"},
        ).status_code
        == 403
    )
    appeal = creator.post(
        f"/v1/marketplace/creator/submissions/{item_id}/appeals",
        json={"reason": "원작자 직접 작성 증빙 및 출처 확인 자료를 제출합니다."},
    )
    assert appeal.status_code == 201
    appeal_id = appeal.json()["id"]

    # Duplicate open appeal rejected.
    assert (
        creator.post(
            f"/v1/marketplace/creator/submissions/{item_id}/appeals",
            json={"reason": "중복 이의 제기"},
        ).status_code
        == 409
    )

    upheld = reviewer.post(
        f"/v1/admin/marketplace/appeals/{item_id}/{appeal_id}",
        json={"decision": "upheld", "note": "원작자 증빙 확인, 배포 재개"},
    )
    assert upheld.status_code == 200 and upheld.json()["status"] == "upheld"

    # Restored to catalog and downloadable again.
    assert item_id in [i["id"] for i in buyer_new.get("/v1/marketplace").json()["items"]]
    resumed = founder_client("buyer-4").post(
        f"/v1/marketplace/items/{item_id}/receive",
        headers={"Idempotency-Key": "buy-4"},
        json={"version": 1},
    )
    assert resumed.status_code == 200
