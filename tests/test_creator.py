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
    monkeypatch.delenv("GRIGO_ADMIN_FOUNDER_LINKS", raising=False)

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

    # Reserved official team name blocked in both author and source, including NFD & zero-width bypasses.
    for fake_team in ("GRiGO 팀", "GRiGO\u200b팀", "GRiGO \u1110\u1175\u11b7"):
        assert (
            creator.post(
                "/v1/marketplace/creator/submissions",
                headers={"Idempotency-Key": f"bad-author-{len(fake_team)}"},
                json={**CRAFT_SUBMISSION, "author": fake_team},
            ).status_code
            == 422
        )
        assert (
            creator.post(
                "/v1/marketplace/creator/submissions",
                headers={"Idempotency-Key": f"bad-source-{len(fake_team)}"},
                json={**CRAFT_SUBMISSION, "source": fake_team},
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

    # Unvalidated schemaVersion 2 section specs and site-scoped upload image references are rejected.
    section_spec = {
        "schemaVersion": 2,
        "pageType": "landing",
        "siteName": "섹션 템플릿",
        "theme": "clean-blue",
        "blocks": [
            {
                "id": "hero",
                "type": "HeroBanner",
                "variant": "center",
                "props": {"image": "asset_upload_0123456789abcdef0123456789abcdef"},
            }
        ],
    }
    assert (
        creator.post(
            "/v1/marketplace/creator/submissions",
            headers={"Idempotency-Key": "bad-section-spec"},
            json={**CRAFT_SUBMISSION, "spec": section_spec},
        ).status_code
        == 422
    )
    assert (
        creator.post(
            "/v1/marketplace/creator/submissions",
            headers={"Idempotency-Key": "bad-upload-ref"},
            json={
                **FITNESS_PROMPT,
                "content": "이미지 asset_upload_0123456789abcdef0123456789abcdef 를 사용해 주세요.",
            },
        ).status_code
        == 422
    )


def test_self_approval_blocked_version_rereview_and_catalog_publish(monkeypatch):
    monkeypatch.setenv("GRIGO_ADMIN_FOUNDER_LINKS", "ops-cognito-sub=creator-1")
    creator = founder_client("creator-1")
    buyer = founder_client("buyer-1")
    # Operator linked to creator via GRIGO_ADMIN_FOUNDER_LINKS (distinct ID namespace) must be blocked.
    linked_self_admin = admin_client("ops-cognito-sub", role="admin")
    # Operator sharing the creator's browser founder cookie must also be blocked.
    cookie_self_admin = admin_client("ops-separate-id", role="admin")
    cookie_self_admin.cookies.set("grigo_founder", "creator-1")
    viewer = admin_client("ops-viewer", role="viewer")
    reviewer = admin_client("ops-reviewer", role="admin")

    created = creator.post(
        "/v1/marketplace/creator/submissions",
        headers={"Idempotency-Key": "sub-craft-1"},
        json=CRAFT_SUBMISSION,
    )
    assert created.status_code == 201
    assert "reports" not in created.json()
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

    # Viewer cannot review; linked or same-session creator cannot self-approve.
    assert (
        viewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/1/review",
            json={"decision": "approved"},
        ).status_code
        == 403
    )
    for self_op in (linked_self_admin, cookie_self_admin):
        self_res = self_op.post(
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
    assert "reports" not in v2_res.json()
    assert v2_res.json()["currentVersion"] == 2
    assert v2_res.json()["publishedVersion"] == 1
    assert v2_res.json()["versions"][1]["status"] == "pending"

    # Pending queue includes already-approved items that have a newer pending version.
    pending_ids = [i["id"] for i in reviewer.get("/v1/admin/marketplace/submissions?status=pending").json()["items"]]
    assert item_id in pending_ids

    # Still v1 in catalog while v2 is pending.
    assert {i["id"]: i for i in buyer.get("/v1/marketplace").json()["items"]}[item_id]["version"] == 1

    # Self-approval of v2 is still blocked.
    assert (
        linked_self_admin.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/2/review",
            json={"decision": "approved"},
        ).status_code
        == 403
    )

    # Submit v3, approve v3 first, then late approval of older v2 must be blocked (no downgrade).
    v3_res = creator.post(
        f"/v1/marketplace/creator/submissions/{item_id}/versions",
        headers={"Idempotency-Key": "sub-craft-v3"},
        json={
            "title": "도예 공방 소개 템플릿 v3",
            "description": "오시는 길과 주차 안내를 추가한 버전입니다.",
            "source": CRAFT_SUBMISSION["source"],
            "license": "CC-BY-4.0",
            "price": 0,
            "spec": CRAFT_SPEC,
        },
    )
    assert v3_res.status_code == 201
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/3/review",
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    assert {i["id"]: i for i in buyer.get("/v1/marketplace").json()["items"]}[item_id]["version"] == 3

    downgrade = reviewer.post(
        f"/v1/admin/marketplace/submissions/{item_id}/versions/2/review",
        json={"decision": "approved"},
    )
    assert downgrade.status_code == 409
    assert downgrade.json()["detail"] == "VERSION_SUPERSEDED"
    assert {i["id"]: i for i in buyer.get("/v1/marketplace").json()["items"]}[item_id]["version"] == 3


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

    # Creator listing must NEVER expose reporterId, report details, or internal operator IDs.
    mine = creator.get("/v1/marketplace/creator/submissions").json()["items"]
    assert len(mine) == 1
    assert "reports" not in mine[0]
    assert "suspendedBy" not in mine[0]
    assert "reviewedBy" not in mine[0]["versions"][0]
    assert "buyer-new" not in str(mine[0])
    assert "ops-reviewer" not in str(mine[0])

    # Operator listing still sees full reports.
    admin_items = {i["id"]: i for i in reviewer.get("/v1/admin/marketplace/submissions").json()["items"]}
    assert any(r["id"] == report_id and r["reporterId"] == "buyer-new" for r in admin_items[item_id]["reports"])

    reports = reviewer.get("/v1/admin/marketplace/reports?status=open").json()["items"]
    assert any(r["id"] == report_id for r in reports)

    # Creator cannot dismiss a report on their own item via linked operator account.
    self_report_op = admin_client("creator-fit", role="admin")
    assert (
        self_report_op.post(
            f"/v1/admin/marketplace/reports/{item_id}/{report_id}",
            json={"status": "dismissed", "note": "셀프 기각 시도"},
        ).status_code
        == 403
    )

    resolved = reviewer.post(
        f"/v1/admin/marketplace/reports/{item_id}/{report_id}",
        json={"status": "resolved", "note": "저작권 소명 요청 및 임시 배포 중단", "suspend": True},
    )
    assert resolved.status_code == 200 and resolved.json()["status"] == "resolved"

    # Reporter idempotent retry must NOT leak internal resolvedBy or resolutionNote.
    rep_retry = buyer_new.post(
        f"/v1/marketplace/items/{item_id}/report",
        headers={"Idempotency-Key": "rep-1"},
        json={"reason": "copyright", "detail": "출처 표기 확인이 필요한 문구가 포함되어 있습니다."},
    )
    assert rep_retry.status_code == 201
    assert "resolvedBy" not in rep_retry.json()
    assert "resolutionNote" not in rep_retry.json()
    assert "ops-reviewer" not in str(rep_retry.json())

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


def test_rejected_item_upheld_appeal_reopens_version_for_approval(monkeypatch):
    monkeypatch.setenv("GRIGO_ADMIN_FOUNDER_LINKS", "ops-creator-sub=creator-rej")
    creator = founder_client("creator-rej")
    buyer = founder_client("buyer-rej")
    linked_self = admin_client("ops-creator-sub", role="admin")
    reviewer = admin_client("ops-reviewer", role="admin")

    item_id = creator.post(
        "/v1/marketplace/creator/submissions",
        headers={"Idempotency-Key": "sub-rej-1"},
        json=CRAFT_SUBMISSION,
    ).json()["id"]

    # Reject v1.
    rejected = reviewer.post(
        f"/v1/admin/marketplace/submissions/{item_id}/versions/1/review",
        json={"decision": "rejected", "note": "출처 링크 증빙이 부족합니다."},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    # Creator appeals; linked self-admin cannot uphold own appeal.
    appeal_id = creator.post(
        f"/v1/marketplace/creator/submissions/{item_id}/appeals",
        json={"reason": "직접 촬영·작성한 원본 증빙을 첨부했습니다."},
    ).json()["id"]
    assert (
        linked_self.post(
            f"/v1/admin/marketplace/appeals/{item_id}/{appeal_id}",
            json={"decision": "upheld", "note": "셀프 인용 시도"},
        ).status_code
        == 403
    )

    # Independent reviewer upholds -> item AND v1 reopen to pending, so v1 can now be approved.
    upheld = reviewer.post(
        f"/v1/admin/marketplace/appeals/{item_id}/{appeal_id}",
        json={"decision": "upheld", "note": "증빙 확인 완료, 재심사 승인 가능"},
    )
    assert upheld.status_code == 200 and upheld.json()["status"] == "upheld"

    approved = reviewer.post(
        f"/v1/admin/marketplace/submissions/{item_id}/versions/1/review",
        json={"decision": "approved", "note": "재심사 승인"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["publishedVersion"] == 1
    assert item_id in [i["id"] for i in buyer.get("/v1/marketplace").json()["items"]]

    # Creator listing hides decidedBy/reviewedBy even after appeal & approval.
    mine = creator.get("/v1/marketplace/creator/submissions").json()["items"][0]
    assert "decidedBy" not in mine["appeals"][0]
    assert "ops-reviewer" not in str(mine)


def test_appeal_scoped_to_target_version_and_cognito_link_guard(monkeypatch):
    creator = founder_client("creator-scope")
    reviewer = admin_client("ops-reviewer", role="admin")

    item_id = creator.post(
        "/v1/marketplace/creator/submissions",
        headers={"Idempotency-Key": "sub-scope-1"},
        json=CRAFT_SUBMISSION,
    ).json()["id"]

    # Cognito mode requires operator entry in GRIGO_ADMIN_FOUNDER_LINKS.
    monkeypatch.setenv("GRIGO_ADMIN_AUTH_MODE", "cognito")
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/1/review",
            json={"decision": "rejected", "note": "출처 미기재"},
        ).status_code
        == 503
    )
    monkeypatch.setenv("GRIGO_ADMIN_FOUNDER_LINKS", "ops-reviewer=")

    # Reject v1 -> open rejection appeal for v1.
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/1/review",
            json={"decision": "rejected", "note": "출처 미기재"},
        ).status_code
        == 200
    )
    v1_appeal = creator.post(
        f"/v1/marketplace/creator/submissions/{item_id}/appeals",
        json={"reason": "v1 출처 보완 설명입니다.", "version": 1},
    )
    assert v1_appeal.status_code == 201
    v1_appeal_id = v1_appeal.json()["id"]

    # Submit v2, approve v2, then suspend the item.
    assert (
        creator.post(
            f"/v1/marketplace/creator/submissions/{item_id}/versions",
            headers={"Idempotency-Key": "sub-scope-v2"},
            json={
                "title": "도예 공방 v2",
                "description": "설명 보강 버전입니다.",
                "source": CRAFT_SUBMISSION["source"],
                "license": "CC-BY-4.0",
                "price": 0,
                "spec": CRAFT_SPEC,
            },
        ).status_code
        == 201
    )
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/2/review",
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/suspend",
            json={"reason": "권리 확인 필요로 임시 중단"},
        ).status_code
        == 200
    )

    # Upholding the old v1 rejection appeal must NOT clear the unrelated suspension,
    # and since v2 is already published, v1 transitions to 'superseded' instead of 'pending'.
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/appeals/{item_id}/{v1_appeal_id}",
            json={"decision": "upheld", "note": "v1 소명 인정"},
        ).status_code
        == 200
    )
    admin_item = reviewer.get("/v1/admin/marketplace/submissions").json()["items"][0]
    assert admin_item["status"] == "suspended"
    assert admin_item["versions"][0]["status"] == "superseded"

    # Submitting a new appeal for an already-superseded version is blocked.
    assert (
        creator.post(
            f"/v1/marketplace/creator/submissions/{item_id}/appeals",
            json={"reason": "이미 구버전인 v1에 대한 재이의 시도", "version": 1},
        ).status_code
        == 409
    )

    # Creator can still submit a separate suspension appeal and restore it.
    susp_appeal = creator.post(
        f"/v1/marketplace/creator/submissions/{item_id}/appeals",
        json={"reason": "배포 중단 해제 소명 자료를 제출합니다."},
    )
    assert susp_appeal.status_code == 201 and susp_appeal.json()["target"] == "suspension"
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/appeals/{item_id}/{susp_appeal.json()['id']}",
            json={"decision": "upheld", "note": "중단 해제"},
        ).status_code
        == 200
    )

    # Approved item with a rejected v3 update can appeal v3 rejection directly.
    assert (
        creator.post(
            f"/v1/marketplace/creator/submissions/{item_id}/versions",
            headers={"Idempotency-Key": "sub-scope-v3"},
            json={
                "title": "도예 공방 v3",
                "description": "업데이트 버전입니다.",
                "source": CRAFT_SUBMISSION["source"],
                "license": "CC-BY-4.0",
                "price": 0,
                "spec": CRAFT_SPEC,
            },
        ).status_code
        == 201
    )
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/3/review",
            json={"decision": "rejected", "note": "설명 보완 필요"},
        ).status_code
        == 200
    )
    v3_appeal = creator.post(
        f"/v1/marketplace/creator/submissions/{item_id}/appeals",
        json={"reason": "v3 설명 근거를 제출합니다.", "version": 3},
    )
    assert v3_appeal.status_code == 201 and v3_appeal.json()["version"] == 3
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/appeals/{item_id}/{v3_appeal.json()['id']}",
            json={"decision": "upheld", "note": "v3 재심사 허용"},
        ).status_code
        == 200
    )
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/3/review",
            json={"decision": "approved"},
        ).status_code
        == 200
    )


def test_creator_item_limit_and_pagination(monkeypatch):
    from packages import creator as creator_mod

    monkeypatch.setattr(creator_mod, "MAX_ITEMS_PER_CREATOR", 2)
    monkeypatch.setattr(creator_mod, "MAX_VERSIONS_PER_ITEM", 2)
    creator = founder_client("creator-cap")
    buyer = founder_client("buyer-cap")
    reviewer = admin_client("ops-reviewer", role="admin")

    first_id = None
    for i in range(2):
        res = creator.post(
            "/v1/marketplace/creator/submissions",
            headers={"Idempotency-Key": f"cap-{i}"},
            json={**FITNESS_PROMPT, "title": f"프롬프트 {i}"},
        )
        assert res.status_code == 201
        if first_id is None:
            first_id = res.json()["id"]

    # 3rd distinct item hits the per-creator cap, while idempotent retry still succeeds.
    assert (
        creator.post(
            "/v1/marketplace/creator/submissions",
            headers={"Idempotency-Key": "cap-2"},
            json={**FITNESS_PROMPT, "title": "프롬프트 2"},
        ).status_code
        == 409
    )
    assert (
        creator.post(
            "/v1/marketplace/creator/submissions",
            headers={"Idempotency-Key": "cap-0"},
            json={**FITNESS_PROMPT, "title": "프롬프트 0"},
        ).status_code
        == 201
    )

    # Per-item version cap blocks v3 while allowing v2.
    assert (
        creator.post(
            f"/v1/marketplace/creator/submissions/{first_id}/versions",
            headers={"Idempotency-Key": "ver-2"},
            json={
                "title": "프롬프트 0 v2",
                "description": "두 번째 버전입니다.",
                "source": FITNESS_PROMPT["source"],
                "license": FITNESS_PROMPT["license"],
                "price": 1,
                "content": FITNESS_PROMPT["content"],
            },
        ).status_code
        == 201
    )
    assert (
        creator.post(
            f"/v1/marketplace/creator/submissions/{first_id}/versions",
            headers={"Idempotency-Key": "ver-3"},
            json={
                "title": "프롬프트 0 v3",
                "description": "세 번째 버전입니다.",
                "source": FITNESS_PROMPT["source"],
                "license": FITNESS_PROMPT["license"],
                "price": 1,
                "content": FITNESS_PROMPT["content"],
            },
        ).status_code
        == 409
    )

    page1 = reviewer.get("/v1/admin/marketplace/submissions?limit=1&offset=0").json()["items"]
    page2 = reviewer.get("/v1/admin/marketplace/submissions?limit=1&offset=1").json()["items"]
    assert len(page1) == 1 and len(page2) == 1 and page1[0]["id"] != page2[0]["id"]

    # Reporting a built-in team CATALOG item cannot be resolved with suspend=True (409), report stays open.
    cat_rep = buyer.post(
        "/v1/marketplace/items/portfolio/report",
        headers={"Idempotency-Key": "cat-rep-1"},
        json={"reason": "other", "detail": "공식 카탈로그 템플릿 오탈자 제보입니다."},
    )
    assert cat_rep.status_code == 201
    cat_rep_id = cat_rep.json()["id"]
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/reports/portfolio/{cat_rep_id}",
            json={"status": "resolved", "note": "중단 시도", "suspend": True},
        ).status_code
        == 409
    )
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/reports/portfolio/{cat_rep_id}",
            json={"status": "resolved", "note": "팀 확인 완료", "suspend": False},
        ).status_code
        == 200
    )


def test_receipt_source_rollback_safe_and_catalog_pagination():
    from packages.local import db, get
    from packages.marketplace import CATALOG

    creator = founder_client("creator-cat")
    buyer = founder_client("buyer-cat")
    reviewer = admin_client("ops-reviewer", role="admin")

    # Publish 2 external items.
    ext_ids = []
    for idx in range(2):
        res = creator.post(
            "/v1/marketplace/creator/submissions",
            headers={"Idempotency-Key": f"ext-pub-{idx}"},
            json={**CRAFT_SUBMISSION, "title": f"공방 템플릿 {idx}"},
        )
        assert res.status_code == 201
        eid = res.json()["id"]
        assert (
            reviewer.post(
                f"/v1/admin/marketplace/submissions/{eid}/versions/1/review",
                json={"decision": "approved"},
            ).status_code
            == 200
        )
        ext_ids.append(eid)

    # Like the first external item and a team item.
    assert buyer.post(f"/v1/marketplace/items/{ext_ids[0]}/like", json={"liked": True}).status_code == 200
    assert buyer.post("/v1/marketplace/items/portfolio/like", json={"liked": True}).status_code == 200

    # Paginate across team + external (2) catalog items using nextOffset.
    expected_total = len(CATALOG) + 2
    collected = []
    offset: int | None = 0
    pages = 0
    while offset is not None:
        body = buyer.get(f"/v1/marketplace?limit=3&offset={offset}").json()
        page = body["items"]
        assert len(page) <= 3
        collected.extend(page)
        offset = body.get("nextOffset")
        pages += 1
        assert pages <= 10
    all_items = {i["id"]: i for i in collected}
    assert pages >= 2
    assert len(collected) == expected_total and len(all_items) == expected_total
    assert all_items["portfolio"]["liked"] is True and all_items["portfolio"]["likes"] == 1
    assert all_items[ext_ids[0]]["liked"] is True and all_items[ext_ids[0]]["likes"] == 1
    assert all_items[ext_ids[1]]["liked"] is False and all_items[ext_ids[1]]["likes"] == 0

    # Receive both a team item and an external item: API exposes source, raw receipt omits source for rollback safety.
    for item_id, expected_source in (
        ("portfolio", "GRiGO 팀"),
        (ext_ids[0], CRAFT_SUBMISSION["source"]),
    ):
        rec = buyer.post(
            f"/v1/marketplace/items/{item_id}/receive",
            headers={"Idempotency-Key": f"rec-{item_id}"},
            json={"version": 1},
        )
        assert rec.status_code == 200
        rid = rec.json()["id"]
        assert rec.json()["item"]["source"] == expected_source
        # Free template receipts preserve spec preview even before /use.
        assert rec.json()["item"]["spec"]["siteName"] == (
            "포트폴리오" if item_id == "portfolio" else CRAFT_SPEC["siteName"]
        )
        with db(read_only=True) as c:
            raw_receipt = get(c, "buyer-cat", "market-receipt", rid)
            meta = get(c, "buyer-cat", "market-receipt-meta", rid)
        assert "source" not in raw_receipt["item"]
        assert meta == {"source": expected_source}

    cat_receipts = {r["item"]["id"]: r for r in buyer.get("/v1/marketplace").json()["receipts"]}
    assert cat_receipts["portfolio"]["item"]["source"] == "GRiGO 팀"
    assert cat_receipts[ext_ids[0]]["item"]["source"] == CRAFT_SUBMISSION["source"]


def test_quoted_malicious_text_open_report_limit_and_pending_queue_transitions():
    creator = founder_client("creator-edge")
    reporter_a = founder_client("reporter-a")
    reporter_b = founder_client("reporter-b")
    reviewer = admin_client("ops-reviewer", role="admin")

    item_id = creator.post(
        "/v1/marketplace/creator/submissions",
        headers={"Idempotency-Key": "edge-sub-1"},
        json=CRAFT_SUBMISSION,
    ).json()["id"]

    # 1. Quoted malicious strings are allowed in review notes, reports, suspension, and appeals; control chars blocked.
    rej = reviewer.post(
        f"/v1/admin/marketplace/submissions/{item_id}/versions/1/review",
        json={"decision": "rejected", "note": "<script> 태그와 javascript: 링크를 제거해 주세요."},
    )
    assert rej.status_code == 200
    assert "<script>" in rej.json()["versions"][0]["reviewNote"]

    # 2. Rejected item -> suspended -> suspension appeal upheld -> returns to 'rejected' (NOT stuck in pending queue).
    susp = reviewer.post(
        f"/v1/admin/marketplace/submissions/{item_id}/suspend",
        json={"reason": "본문에 <iframe src='x'> 의심 문구가 있어 임시 중단합니다."},
    )
    assert susp.status_code == 200
    susp_apl = creator.post(
        f"/v1/marketplace/creator/submissions/{item_id}/appeals",
        json={"reason": "<iframe src='x'> 문구는 삭제할 예정이며 악성 코드가 아닙니다."},
    )
    assert susp_apl.status_code == 201
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/appeals/{item_id}/{susp_apl.json()['id']}",
            json={"decision": "upheld", "note": "<iframe 인용 확인, 중단 해제"},
        ).status_code
        == 200
    )
    pending_ids = [i["id"] for i in reviewer.get("/v1/admin/marketplace/submissions?status=pending").json()["items"]]
    assert item_id not in pending_ids
    rejected_items = {
        i["id"]: i for i in reviewer.get("/v1/admin/marketplace/submissions?status=rejected").json()["items"]
    }
    assert item_id in rejected_items and rejected_items[item_id]["status"] == "rejected"

    # 3. Submit v2 and v3 while pending -> approve v3 -> v2 becomes 'superseded' and item leaves pending queue.
    for ver_idx in (2, 3):
        assert (
            creator.post(
                f"/v1/marketplace/creator/submissions/{item_id}/versions",
                headers={"Idempotency-Key": f"edge-v{ver_idx}"},
                json={
                    "title": f"도예 공방 v{ver_idx}",
                    "description": f"개선 버전 {ver_idx}입니다.",
                    "source": CRAFT_SUBMISSION["source"],
                    "license": "CC-BY-4.0",
                    "price": 0,
                    "spec": CRAFT_SPEC,
                },
            ).status_code
            == 201
        )
    approved_v3 = reviewer.post(
        f"/v1/admin/marketplace/submissions/{item_id}/versions/3/review",
        json={"decision": "approved"},
    )
    assert approved_v3.status_code == 200
    ver_statuses = {v["version"]: v["status"] for v in approved_v3.json()["versions"]}
    assert ver_statuses[2] == "superseded" and ver_statuses[3] == "approved"
    pending_after_v3 = [
        i["id"] for i in reviewer.get("/v1/admin/marketplace/submissions?status=pending").json()["items"]
    ]
    assert item_id not in pending_after_v3

    # 4. Reports: quoted <script>/javascript: allowed, control chars 422, 1 open report per (reporter, item), SQL paging.
    assert (
        reporter_a.post(
            f"/v1/marketplace/items/{item_id}/report",
            headers={"Idempotency-Key": "rep-ctrl"},
            json={"reason": "malicious", "detail": "제어문자\x00포함 신고"},
        ).status_code
        == 422
    )
    rep_a = reporter_a.post(
        f"/v1/marketplace/items/{item_id}/report",
        headers={"Idempotency-Key": "rep-a-1"},
        json={"reason": "malicious", "detail": "설명란에 <script> 와 javascript: 링크가 있습니다."},
    )
    assert rep_a.status_code == 201
    # Same reporter with a new Idempotency-Key is blocked while an open report exists.
    dup_a = reporter_a.post(
        f"/v1/marketplace/items/{item_id}/report",
        headers={"Idempotency-Key": "rep-a-2"},
        json={"reason": "malicious", "detail": "같은 작품 중복 신고 시도입니다."},
    )
    assert dup_a.status_code == 409 and dup_a.json()["detail"] == "REPORT_ALREADY_OPEN"

    # Another reporter can still report the same item; SQL limit/offset paginates cleanly.
    rep_b = reporter_b.post(
        f"/v1/marketplace/items/{item_id}/report",
        headers={"Idempotency-Key": "rep-b-1"},
        json={"reason": "spam", "detail": "홍보성 반복 문구가 포함되어 있습니다."},
    )
    assert rep_b.status_code == 201
    rp1 = reviewer.get("/v1/admin/marketplace/reports?status=open&limit=1&offset=0").json()["items"]
    rp2 = reviewer.get("/v1/admin/marketplace/reports?status=open&limit=1&offset=1").json()["items"]
    assert len(rp1) == 1 and len(rp2) == 1 and rp1[0]["id"] != rp2[0]["id"]

    # After closing reporter_a's open report, reporter_a can submit a new report.
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/reports/{item_id}/{rep_a.json()['id']}",
            json={"status": "dismissed", "note": "<script> 인용 확인 결과 정상"},
        ).status_code
        == 200
    )
    rep_a_again = reporter_a.post(
        f"/v1/marketplace/items/{item_id}/report",
        headers={"Idempotency-Key": "rep-a-3"},
        json={"reason": "other", "detail": "이전 신고 종결 후 새 신고입니다."},
    )
    assert rep_a_again.status_code == 201


def test_paid_template_spec_gate_links_rejection_form_modules_and_suspend_id():
    from packages.local import db, get

    creator = founder_client("creator-sec")
    buyer = founder_client("buyer-sec")
    reviewer = admin_client("ops-reviewer", role="admin")

    # 1. Templates with spec.links (even empty list) are rejected on submit and submit_version.
    for bad_links in (
        [],
        [{"id": "go-intro", "label": "소개 보기", "target": {"kind": "section", "blockId": "intro"}}],
    ):
        assert (
            creator.post(
                "/v1/marketplace/creator/submissions",
                headers={"Idempotency-Key": f"bad-links-{len(bad_links)}"},
                json={**CRAFT_SUBMISSION, "spec": {**CRAFT_SPEC, "links": bad_links}},
            ).status_code
            == 422
        )

    # 2. Paid external template with spec.form derives modules=['forms'] and hides spec until used.
    form_spec = {
        **CRAFT_SPEC,
        "form": {
            "title": "수업 문의",
            "purpose": "원데이 클래스 일정 안내",
            "submitLabel": "문의 보내기",
            "doneMessage": "접수되었습니다.",
            "fields": [{"id": "phone", "label": "연락처", "type": "phone", "required": True}],
        },
    }
    paid_item_id = creator.post(
        "/v1/marketplace/creator/submissions",
        headers={"Idempotency-Key": "paid-form-tpl"},
        json={**CRAFT_SUBMISSION, "title": "유료 공방 신청 템플릿", "price": 1, "spec": form_spec},
    ).json()["id"]
    assert (
        creator.post(
            f"/v1/marketplace/creator/submissions/{paid_item_id}/versions",
            headers={"Idempotency-Key": "bad-links-v2"},
            json={
                "title": "링크 포함 업데이트",
                "description": "링크 포함 테스트 버전입니다.",
                "source": CRAFT_SUBMISSION["source"],
                "license": "CC-BY-4.0",
                "price": 1,
                "spec": {**CRAFT_SPEC, "links": []},
            },
        ).status_code
        == 422
    )
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{paid_item_id}/versions/1/review",
            json={"decision": "approved"},
        ).status_code
        == 200
    )

    # Catalog & like responses omit spec for paid templates (both built-in 'business' and external),
    # while still exposing derived modules & requirements.
    cat_items = {i["id"]: i for i in buyer.get("/v1/marketplace").json()["items"]}
    assert "spec" not in cat_items["business"]
    assert "spec" not in cat_items[paid_item_id]
    assert cat_items[paid_item_id]["modules"] == ["forms"]
    assert any(req["id"] == "forms" for req in cat_items[paid_item_id]["requirements"])
    assert "spec" in cat_items["portfolio"]

    liked = buyer.post(f"/v1/marketplace/items/{paid_item_id}/like", json={"liked": True})
    assert liked.status_code == 200 and "spec" not in liked.json()

    # Unused receipt and refunded receipt must NOT expose spec.
    rec1 = buyer.post(
        f"/v1/marketplace/items/{paid_item_id}/receive",
        headers={"Idempotency-Key": "buy-paid-1"},
        json={"version": 1},
    )
    assert rec1.status_code == 200 and "spec" not in rec1.json()["item"]
    refunded = buyer.post(f"/v1/marketplace/receipts/{rec1.json()['id']}/refund")
    assert refunded.status_code == 200 and "spec" not in refunded.json()["item"]

    # After purchasing and calling /use, spec IS exposed and market-template-job records modules=['forms'].
    rec2 = buyer.post(
        f"/v1/marketplace/items/{paid_item_id}/receive",
        headers={"Idempotency-Key": "buy-paid-2"},
        json={"version": 1},
    )
    assert rec2.status_code == 200 and "spec" not in rec2.json()["item"]
    used = buyer.post(f"/v1/marketplace/receipts/{rec2.json()['id']}/use")
    assert used.status_code == 200
    assert used.json()["item"]["spec"]["siteName"] == CRAFT_SPEC["siteName"]
    with db(read_only=True) as c:
        meta = get(c, used.json()["siteId"], "market-template-job", rec2.json()["id"])
    assert meta["modules"] == ["forms"]

    # 3. Older suspension appeal upheld must NOT lift a newer suspension (suspendId scoping).
    susp_a = reviewer.post(
        f"/v1/admin/marketplace/submissions/{paid_item_id}/suspend",
        json={"reason": "1차 사유: 출처 표기 확인 필요"},
    )
    assert susp_a.status_code == 200
    apl_a = creator.post(
        f"/v1/marketplace/creator/submissions/{paid_item_id}/appeals",
        json={"reason": "1차 출처 표기 소명 자료를 제출합니다."},
    )
    assert apl_a.status_code == 201

    susp_b = reviewer.post(
        f"/v1/admin/marketplace/submissions/{paid_item_id}/suspend",
        json={"reason": "2차 사유: 별도 정책 위반 신고 접수"},
    )
    assert susp_b.status_code == 200
    assert susp_b.json()["suspendId"] != susp_a.json()["suspendId"]

    # Upholding appeal A must leave suspension B active and explicitly report restored=False.
    upheld_a = reviewer.post(
        f"/v1/admin/marketplace/appeals/{paid_item_id}/{apl_a.json()['id']}",
        json={"decision": "upheld", "note": "1차 사유 소명 인정"},
    )
    assert upheld_a.status_code == 200
    assert upheld_a.json()["restored"] is False
    assert upheld_a.json()["itemStatus"] == "suspended"
    still_susp = {
        i["id"]: i for i in reviewer.get("/v1/admin/marketplace/submissions?status=suspended").json()["items"]
    }
    assert paid_item_id in still_susp
    assert still_susp[paid_item_id]["suspendId"] == susp_b.json()["suspendId"]
    assert still_susp[paid_item_id]["suspendReason"] == "2차 사유: 별도 정책 위반 신고 접수"

    # Creator can appeal suspension B separately, and upholding B restores the item (restored=True).
    apl_b = creator.post(
        f"/v1/marketplace/creator/submissions/{paid_item_id}/appeals",
        json={"reason": "2차 정책 위반 사유 소명 자료를 제출합니다."},
    )
    assert apl_b.status_code == 201
    upheld_b = reviewer.post(
        f"/v1/admin/marketplace/appeals/{paid_item_id}/{apl_b.json()['id']}",
        json={"decision": "upheld", "note": "2차 사유 소명 확인, 배포 재개"},
    )
    assert upheld_b.status_code == 200
    assert upheld_b.json()["restored"] is True
    assert upheld_b.json()["itemStatus"] == "approved"
    assert paid_item_id in [i["id"] for i in buyer.get("/v1/marketplace").json()["items"]]


def test_catalog_approval_order_and_pending_queue_fifo_order(monkeypatch):
    from packages import creator as creator_mod
    from packages.marketplace import CATALOG

    # Deterministic increasing timestamps independent of random UUID item IDs.
    ticks = iter(f"2027-01-02T00:00:{i:02d}.000000+00:00" for i in range(1, 30))
    monkeypatch.setattr(creator_mod, "_now", lambda: next(ticks))

    creator = founder_client("creator-order")
    buyer = founder_client("buyer-order")
    reviewer = admin_client("ops-reviewer", role="admin")

    ids = []
    for idx in range(3):
        res = creator.post(
            "/v1/marketplace/creator/submissions",
            headers={"Idempotency-Key": f"ord-{idx}"},
            json={**CRAFT_SUBMISSION, "title": f"순서 확인 템플릿 {idx}"},
        )
        assert res.status_code == 201
        ids.append(res.json()["id"])

    # Pending queue is FIFO by submission time (oldest first: ids[0], ids[1], ids[2]).
    pending_ids = [
        i["id"] for i in reviewer.get("/v1/admin/marketplace/submissions?status=pending").json()["items"]
    ]
    assert pending_ids == ids

    # Approve ids[2] first, then ids[0] -> catalog lists newest approval first (ids[0] before ids[2]).
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{ids[2]}/versions/1/review",
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{ids[0]}/versions/1/review",
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    ext_catalog_ids = [
        i["id"] for i in buyer.get("/v1/marketplace").json()["items"] if i["id"] not in CATALOG
    ]
    assert ext_catalog_ids == [ids[0], ids[2]]

    # Submitting v2 for already-approved ids[0] places it AFTER older waiting ids[1] in pending queue.
    assert (
        creator.post(
            f"/v1/marketplace/creator/submissions/{ids[0]}/versions",
            headers={"Idempotency-Key": "ord-0-v2"},
            json={
                "title": "순서 확인 템플릿 0 v2",
                "description": "재심사 버전입니다.",
                "source": CRAFT_SUBMISSION["source"],
                "license": "CC-BY-4.0",
                "price": 0,
                "spec": CRAFT_SPEC,
            },
        ).status_code
        == 201
    )
    pending_after_v2 = [
        i["id"] for i in reviewer.get("/v1/admin/marketplace/submissions?status=pending").json()["items"]
    ]
    assert pending_after_v2 == [ids[1], ids[0]]


def test_unpublished_status_stays_pending_while_any_version_is_pending():
    creator = founder_client("creator-multi-pending")
    reviewer = admin_client("ops-reviewer", role="admin")

    # Case 1: Unpublished item has v1 and v2 both pending -> rejecting v1 keeps item status 'pending'.
    item_id = creator.post(
        "/v1/marketplace/creator/submissions",
        headers={"Idempotency-Key": "mp-1"},
        json=CRAFT_SUBMISSION,
    ).json()["id"]
    assert (
        creator.post(
            f"/v1/marketplace/creator/submissions/{item_id}/versions",
            headers={"Idempotency-Key": "mp-2"},
            json={
                "title": "도예 공방 v2",
                "description": "두 번째 대기 버전입니다.",
                "source": CRAFT_SUBMISSION["source"],
                "license": "CC-BY-4.0",
                "price": 0,
                "spec": CRAFT_SPEC,
            },
        ).status_code
        == 201
    )
    rej_v1 = reviewer.post(
        f"/v1/admin/marketplace/submissions/{item_id}/versions/1/review",
        json={"decision": "rejected", "note": "v1 설명 보완 필요"},
    )
    assert rej_v1.status_code == 200
    assert rej_v1.json()["status"] == "pending"
    assert item_id not in [
        i["id"] for i in reviewer.get("/v1/admin/marketplace/submissions?status=rejected").json()["items"]
    ]
    assert item_id in [
        i["id"] for i in reviewer.get("/v1/admin/marketplace/submissions?status=pending").json()["items"]
    ]

    # Case 2: Unpublished item has v2 pending and latest v3 rejected -> suspend -> appeal upheld -> still 'pending'.
    assert (
        creator.post(
            f"/v1/marketplace/creator/submissions/{item_id}/versions",
            headers={"Idempotency-Key": "mp-3"},
            json={
                "title": "도예 공방 v3",
                "description": "세 번째 대기 버전입니다.",
                "source": CRAFT_SUBMISSION["source"],
                "license": "CC-BY-4.0",
                "price": 0,
                "spec": CRAFT_SPEC,
            },
        ).status_code
        == 201
    )
    rej_v3 = reviewer.post(
        f"/v1/admin/marketplace/submissions/{item_id}/versions/3/review",
        json={"decision": "rejected", "note": "v3 반려"},
    )
    assert rej_v3.status_code == 200 and rej_v3.json()["status"] == "pending"
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/suspend",
            json={"reason": "임시 확인을 위해 중단합니다."},
        ).status_code
        == 200
    )
    apl = creator.post(
        f"/v1/marketplace/creator/submissions/{item_id}/appeals",
        json={"reason": "중단 해제 소명 자료를 제출합니다."},
    )
    assert apl.status_code == 201
    upheld = reviewer.post(
        f"/v1/admin/marketplace/appeals/{item_id}/{apl.json()['id']}",
        json={"decision": "upheld", "note": "중단 해제"},
    )
    assert upheld.status_code == 200
    assert upheld.json()["restored"] is True
    assert upheld.json()["itemStatus"] == "pending"


def test_submission_lists_return_version_summaries_and_detail_endpoints_return_payloads():
    creator = founder_client("creator-sum")
    other = founder_client("other-founder")
    reviewer = admin_client("ops-reviewer", role="admin")

    tpl_id = creator.post(
        "/v1/marketplace/creator/submissions",
        headers={"Idempotency-Key": "sum-tpl"},
        json=CRAFT_SUBMISSION,
    ).json()["id"]
    prompt_id = creator.post(
        "/v1/marketplace/creator/submissions",
        headers={"Idempotency-Key": "sum-prompt"},
        json=FITNESS_PROMPT,
    ).json()["id"]

    # Both creator and admin list endpoints omit heavy spec/content payloads in versions.
    for items in (
        creator.get("/v1/marketplace/creator/submissions").json()["items"],
        reviewer.get("/v1/admin/marketplace/submissions").json()["items"],
    ):
        by_id = {i["id"]: i for i in items}
        assert "spec" not in by_id[tpl_id]["versions"][0]
        assert "content" not in by_id[tpl_id]["versions"][0]
        assert by_id[tpl_id]["versions"][0]["status"] == "pending"
        assert "content" not in by_id[prompt_id]["versions"][0]
        assert by_id[prompt_id]["versions"][0]["title"] == FITNESS_PROMPT["title"]

    # Detail and single-version endpoints return full spec/content with ownership & redaction enforced.
    assert other.get(f"/v1/marketplace/creator/submissions/{tpl_id}").status_code == 403
    assert other.get(f"/v1/marketplace/creator/submissions/{tpl_id}/versions/1").status_code == 403

    my_detail = creator.get(f"/v1/marketplace/creator/submissions/{tpl_id}")
    assert my_detail.status_code == 200
    assert my_detail.json()["versions"][0]["spec"]["siteName"] == CRAFT_SPEC["siteName"]
    assert "submittedBy" not in my_detail.json()["versions"][0]
    assert "reports" not in my_detail.json()

    my_ver = creator.get(f"/v1/marketplace/creator/submissions/{prompt_id}/versions/1")
    assert my_ver.status_code == 200
    assert my_ver.json()["content"] == FITNESS_PROMPT["content"]
    assert "submittedBy" not in my_ver.json()

    admin_detail = reviewer.get(f"/v1/admin/marketplace/submissions/{tpl_id}")
    assert admin_detail.status_code == 200
    assert admin_detail.json()["versions"][0]["spec"]["siteName"] == CRAFT_SPEC["siteName"]
    assert admin_detail.json()["versions"][0]["submittedBy"] == "creator-sum"

    admin_ver = reviewer.get(f"/v1/admin/marketplace/submissions/{prompt_id}/versions/1")
    assert admin_ver.status_code == 200
    assert admin_ver.json()["content"] == FITNESS_PROMPT["content"]
    assert admin_ver.json()["submittedBy"] == "creator-sum"


def test_overlapping_suspensions_require_all_resolved_and_block_self_suspend(monkeypatch):
    monkeypatch.setenv("GRIGO_ADMIN_FOUNDER_LINKS", "ops-self-sub=creator-susp")
    creator = founder_client("creator-susp")
    buyer = founder_client("buyer-susp")
    self_op = admin_client("ops-self-sub", role="admin")
    reviewer = admin_client("ops-reviewer", role="admin")

    item_id = creator.post(
        "/v1/marketplace/creator/submissions",
        headers={"Idempotency-Key": "susp-overlap-1"},
        json=CRAFT_SUBMISSION,
    ).json()["id"]
    assert (
        reviewer.post(
            f"/v1/admin/marketplace/submissions/{item_id}/versions/1/review",
            json={"decision": "approved"},
        ).status_code
        == 200
    )

    # Linked operator cannot suspend their own item.
    assert (
        self_op.post(
            f"/v1/admin/marketplace/submissions/{item_id}/suspend",
            json={"reason": "본인 작품 중단 사유 덮어쓰기 시도"},
        ).status_code
        == 403
    )

    # Suspend A (copyright), then suspend B (spam) while A is unresolved.
    susp_a = reviewer.post(
        f"/v1/admin/marketplace/submissions/{item_id}/suspend",
        json={"reason": "A: 저작권 침해 신고 확인 필요"},
    )
    assert susp_a.status_code == 200
    sid_a = susp_a.json()["suspendId"]

    susp_b = reviewer.post(
        f"/v1/admin/marketplace/submissions/{item_id}/suspend",
        json={"reason": "B: 스팸성 홍보 문구 신고 접수"},
    )
    assert susp_b.status_code == 200
    sid_b = susp_b.json()["suspendId"]
    assert [s["id"] for s in susp_b.json()["activeSuspensions"]] == [sid_a, sid_b]

    # Creator listing exposes activeSuspensions without leaking suspendedBy.
    mine = creator.get(f"/v1/marketplace/creator/submissions/{item_id}").json()
    assert [s["id"] for s in mine["activeSuspensions"]] == [sid_a, sid_b]
    assert "ops-reviewer" not in str(mine)

    # Creator appeals ONLY B (newer) and B is upheld -> A is still active, so item MUST stay suspended!
    apl_b = creator.post(
        f"/v1/marketplace/creator/submissions/{item_id}/appeals",
        json={"reason": "B: 스팸 문구가 아님을 소명합니다.", "suspendId": sid_b},
    )
    assert apl_b.status_code == 201 and apl_b.json()["suspendId"] == sid_b
    upheld_b = reviewer.post(
        f"/v1/admin/marketplace/appeals/{item_id}/{apl_b.json()['id']}",
        json={"decision": "upheld", "note": "B 사유는 소명 인정"},
    )
    assert upheld_b.status_code == 200
    assert upheld_b.json()["restored"] is False
    assert upheld_b.json()["itemStatus"] == "suspended"

    # Item stays removed from catalog and its active suspension rolls back to A.
    assert item_id not in [i["id"] for i in buyer.get("/v1/marketplace").json()["items"]]
    detail = reviewer.get(f"/v1/admin/marketplace/submissions/{item_id}").json()
    assert detail["status"] == "suspended"
    assert detail["suspendId"] == sid_a
    assert detail["suspendReason"] == "A: 저작권 침해 신고 확인 필요"
    assert [s["id"] for s in detail["activeSuspensions"]] == [sid_a]

    # Appealing already-resolved suspension B is now rejected.
    assert (
        creator.post(
            f"/v1/marketplace/creator/submissions/{item_id}/appeals",
            json={"reason": "이미 해제된 B에 대한 재이의 시도", "suspendId": sid_b},
        ).status_code
        == 409
    )

    # Now appealing and upholding A clears the last active suspension -> item is restored.
    apl_a = creator.post(
        f"/v1/marketplace/creator/submissions/{item_id}/appeals",
        json={"reason": "A: 저작권 원작자 증빙 자료를 제출합니다."},
    )
    assert apl_a.status_code == 201 and apl_a.json()["suspendId"] == sid_a
    upheld_a = reviewer.post(
        f"/v1/admin/marketplace/appeals/{item_id}/{apl_a.json()['id']}",
        json={"decision": "upheld", "note": "A 사유 증빙 확인, 최종 복구"},
    )
    assert upheld_a.status_code == 200
    assert upheld_a.json()["restored"] is True
    assert upheld_a.json()["itemStatus"] == "approved"
    assert item_id in [i["id"] for i in buyer.get("/v1/marketplace").json()["items"]]
