"""External creator marketplace submissions, versioned review, reports, suspension, and appeals (#193).

All state lives in records(site='marketplace') so it works identically on SQLite and RDS PostgreSQL
under grigo_web_control without requiring extra DDL.
"""

import json
import re
from datetime import UTC, datetime
from os import getenv
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, model_validator

from packages.local import get, once, put
from packages.sitespec import Landing, Strict

SITE = "marketplace"
ALLOWED_LICENSES = (
    "GRiGO 자유 이용",
    "CC-BY-4.0",
    "CC0-1.0",
    "상업적 이용 가능(출처 표시)",
)
LicenseType = Literal[
    "GRiGO 자유 이용",
    "CC-BY-4.0",
    "CC0-1.0",
    "상업적 이용 가능(출처 표시)",
]
ItemKind = Literal["template", "article", "prompt"]
ReportReason = Literal["copyright", "malicious", "spam", "policy", "other"]

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SCRIPT_PATTERNS = (
    re.compile(r"<\s*/?\s*(?:script|iframe|object|embed|svg|style|link|meta|base|form)\b", re.IGNORECASE),
    re.compile(r"\b(?:javascript|vbscript)\s*:", re.IGNORECASE),
    re.compile(r"data\s*:\s*text/html", re.IGNORECASE),
    re.compile(r"\bon[a-z]{2,20}\s*=", re.IGNORECASE),
    re.compile(r"\b(?:eval|Function)\s*\(", re.IGNORECASE),
    re.compile(r"\b(?:document\.cookie|window\.location|localStorage|sessionStorage)\b", re.IGNORECASE),
)
_RESERVED_AUTHOR = "grigo팀"
_UPLOAD_REF = re.compile(r"\basset_upload_[a-f0-9]+\b", re.IGNORECASE)


def linked_founder_ids(reviewer_id: str, request_founder_id: str | None = None) -> set[str]:
    """Return founder IDs owned by this operator (direct ID, current founder cookie, or GRIGO_ADMIN_FOUNDER_LINKS)."""
    ids = {reviewer_id}
    if request_founder_id:
        ids.add(request_founder_id)
    raw = getenv("GRIGO_ADMIN_FOUNDER_LINKS", "")
    for entry in raw.split(","):
        op_id, sep, founders = entry.partition("=")
        if not sep or op_id.strip() != reviewer_id:
            continue
        for fid in founders.split("|"):
            fid = fid.strip()
            if fid:
                ids.add(fid)
    return ids


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def assert_safe_text(value: str, *, allow_angle: bool = False) -> str:
    if _CONTROL_CHARS.search(value):
        raise ValueError("control characters are not allowed")
    if not allow_angle and ("<" in value or ">" in value):
        raise ValueError("HTML angle brackets are not allowed")
    if _UPLOAD_REF.search(value):
        raise ValueError("site-scoped upload image references are not allowed")
    for pattern in _SCRIPT_PATTERNS:
        if pattern.search(value):
            raise ValueError("arbitrary scripts or active HTML are not allowed")
    return value.strip()


def assert_safe_tree(value) -> None:
    if isinstance(value, str):
        assert_safe_text(value, allow_angle=False)
    elif isinstance(value, list):
        for item in value:
            assert_safe_tree(item)
    elif isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str):
                assert_safe_text(k, allow_angle=False)
            assert_safe_tree(v)


class CreatorSubmissionInput(Strict):
    kind: ItemKind
    title: str = Field(min_length=2, max_length=80)
    description: str = Field(min_length=5, max_length=300)
    author: str = Field(min_length=1, max_length=40)
    source: str = Field(min_length=2, max_length=200)
    license: LicenseType
    price: int = Field(default=0, ge=0, le=100)
    spec: Landing | None = None
    content: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def validate_payload(self):
        self.title = assert_safe_text(self.title)
        self.description = assert_safe_text(self.description)
        self.author = assert_safe_text(self.author)
        self.source = assert_safe_text(self.source)
        if re.sub(r"\s+", "", self.author).lower() == _RESERVED_AUTHOR:
            raise ValueError("reserved official team author name")
        if self.kind == "template":
            if self.spec is None or self.content is not None:
                raise ValueError("template requires spec and must not include content")
            assert_safe_tree(self.spec.model_dump(exclude_none=True))
        else:
            if not self.content or not self.content.strip() or self.spec is not None:
                raise ValueError("article and prompt require content and must not include spec")
            self.content = assert_safe_text(self.content)
        return self


class CreatorVersionInput(Strict):
    title: str = Field(min_length=2, max_length=80)
    description: str = Field(min_length=5, max_length=300)
    source: str = Field(min_length=2, max_length=200)
    license: LicenseType
    price: int = Field(default=0, ge=0, le=100)
    spec: Landing | None = None
    content: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def validate_fields(self):
        self.title = assert_safe_text(self.title)
        self.description = assert_safe_text(self.description)
        self.source = assert_safe_text(self.source)
        if self.spec is not None:
            assert_safe_tree(self.spec.model_dump(exclude_none=True))
        if self.content is not None:
            self.content = assert_safe_text(self.content)
        return self


class ReviewDecision(Strict):
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def validate_note(self):
        self.note = assert_safe_text(self.note) if self.note else ""
        if self.decision == "rejected" and not self.note:
            raise ValueError("rejection requires a review note")
        return self


class SuspendInput(Strict):
    reason: str = Field(min_length=5, max_length=500)

    @model_validator(mode="after")
    def validate_reason(self):
        self.reason = assert_safe_text(self.reason)
        return self


class ReportInput(Strict):
    reason: ReportReason
    detail: str = Field(min_length=5, max_length=500)

    @model_validator(mode="after")
    def validate_detail(self):
        self.detail = assert_safe_text(self.detail)
        return self


class ReportResolution(Strict):
    status: Literal["resolved", "dismissed"]
    note: str = Field(default="", max_length=500)
    suspend: bool = False

    @model_validator(mode="after")
    def validate_resolution(self):
        self.note = assert_safe_text(self.note) if self.note else ""
        if self.suspend and self.status != "resolved":
            raise ValueError("suspend requires status='resolved'")
        return self


class AppealInput(Strict):
    reason: str = Field(min_length=5, max_length=1000)

    @model_validator(mode="after")
    def validate_reason(self):
        self.reason = assert_safe_text(self.reason)
        return self


class AppealDecision(Strict):
    decision: Literal["upheld", "denied"]
    note: str = Field(min_length=2, max_length=500)

    @model_validator(mode="after")
    def validate_note(self):
        self.note = assert_safe_text(self.note)
        return self


def _all(c, kind: str) -> list[dict]:
    rows = c.execute(
        "SELECT data FROM records WHERE site=? AND kind=? ORDER BY id",
        (SITE, kind),
    ).fetchall()
    return [json.loads(row[0]) for row in rows]


def _versions_of(c, item_id: str) -> list[dict]:
    rows = c.execute(
        "SELECT data FROM records WHERE site=? AND kind='creator-version' AND id>=? AND id<? ORDER BY id",
        (SITE, f"{item_id}:v", f"{item_id}:w"),
    ).fetchall()
    versions = [json.loads(row[0]) for row in rows]
    versions.sort(key=lambda v: v["version"])
    return versions


def get_item(c, item_id: str) -> dict | None:
    return get(c, SITE, "creator-item", item_id)


def get_version(c, item_id: str, version: int) -> dict | None:
    return get(c, SITE, "creator-version", f"{item_id}:v{version:06d}")


def _save_version(c, item_id: str, record: dict) -> None:
    put(c, SITE, "creator-version", f"{item_id}:v{record['version']:06d}", record)


def item_detail(c, item: dict, *, include_reports: bool = True, versions: list[dict] | None = None) -> dict:
    item_id = item["id"]
    ver_list = versions if versions is not None else _versions_of(c, item_id)
    appeals = [a for a in _all(c, "creator-appeal") if a["itemId"] == item_id]
    detail = {**item, "versions": ver_list, "appeals": appeals}
    if include_reports:
        detail["reports"] = [r for r in _all(c, "creator-report") if r["itemId"] == item_id]
    return detail


def published_item(c, item_id: str) -> dict:
    """Return the approved, non-suspended marketplace item, or raise 409/404."""
    item = get_item(c, item_id)
    if item is None:
        raise HTTPException(404, "MARKET_ITEM_UNAVAILABLE")
    if item["status"] == "suspended":
        raise HTTPException(409, "MARKET_ITEM_SUSPENDED")
    pub_ver = item.get("publishedVersion")
    if not pub_ver:
        raise HTTPException(404, "MARKET_ITEM_UNAVAILABLE")
    ver = get_version(c, item_id, pub_ver)
    if ver is None or ver["status"] != "approved":
        raise HTTPException(404, "MARKET_ITEM_UNAVAILABLE")
    result = {
        "id": item_id,
        "version": ver["version"],
        "kind": item["kind"],
        "title": ver["title"],
        "description": ver["description"],
        "author": item["author"],
        "source": ver["source"],
        "license": ver["license"],
        "price": ver["price"],
        "modules": [],
    }
    if ver.get("spec") is not None:
        result["spec"] = ver["spec"]
    if ver.get("content") is not None:
        result["content"] = ver["content"]
    return result


def published_ids(c) -> list[str]:
    return [
        item["id"]
        for item in _all(c, "creator-item")
        if item["status"] != "suspended" and item.get("publishedVersion")
    ]


def submit_new(c, creator_id: str, body: CreatorSubmissionInput, idempotency_key: str) -> dict:
    payload = body.model_dump(exclude_none=True)

    def create(new_id: str) -> str:
        item_id = f"creator_{new_id[:12]}"
        at = _now()
        item = {
            "id": item_id,
            "creatorId": creator_id,
            "author": body.author,
            "kind": body.kind,
            "title": body.title,
            "description": body.description,
            "source": body.source,
            "license": body.license,
            "price": body.price,
            "currentVersion": 1,
            "publishedVersion": None,
            "status": "pending",
            "suspendReason": None,
            "createdAt": at,
            "updatedAt": at,
        }
        ver = {
            "version": 1,
            "title": body.title,
            "description": body.description,
            "source": body.source,
            "license": body.license,
            "price": body.price,
            "spec": payload.get("spec"),
            "content": payload.get("content"),
            "status": "pending",
            "submittedBy": creator_id,
            "submittedAt": at,
            "reviewedBy": None,
            "reviewedAt": None,
            "reviewNote": None,
        }
        put(c, SITE, "creator-item", item_id, item)
        _save_version(c, item_id, ver)
        return item_id

    item_id = once(c, creator_id, "creator-submit", idempotency_key, payload, create)
    return item_detail(c, get_item(c, item_id), include_reports=False)


def submit_version(
    c, creator_id: str, item_id: str, body: CreatorVersionInput, idempotency_key: str
) -> dict:
    item = get_item(c, item_id)
    if item is None:
        raise HTTPException(404, "CREATOR_ITEM_NOT_FOUND")
    if item["creatorId"] != creator_id:
        raise HTTPException(403, "CREATOR_OWNERSHIP_REQUIRED")
    if item["status"] == "suspended":
        raise HTTPException(409, "CREATOR_ITEM_SUSPENDED")
    if item["kind"] == "template":
        if body.spec is None or body.content is not None:
            raise HTTPException(422, "template requires spec and must not include content")
    elif not body.content or not body.content.strip() or body.spec is not None:
        raise HTTPException(422, "article and prompt require content and must not include spec")

    payload = {"itemId": item_id, **body.model_dump(exclude_none=True)}

    def create(_: str) -> int:
        next_ver = item["currentVersion"] + 1
        at = _now()
        ver = {
            "version": next_ver,
            "title": body.title,
            "description": body.description,
            "source": body.source,
            "license": body.license,
            "price": body.price,
            "spec": payload.get("spec"),
            "content": payload.get("content"),
            "status": "pending",
            "submittedBy": creator_id,
            "submittedAt": at,
            "reviewedBy": None,
            "reviewedAt": None,
            "reviewNote": None,
        }
        item["currentVersion"] = next_ver
        item["updatedAt"] = at
        if not item.get("publishedVersion"):
            item["status"] = "pending"
        put(c, SITE, "creator-item", item_id, item)
        _save_version(c, item_id, ver)
        return next_ver

    once(c, creator_id, "creator-version", idempotency_key, payload, create)
    return item_detail(c, get_item(c, item_id), include_reports=False)


def list_submissions(
    c,
    *,
    creator_id: str | None = None,
    status: str | None = None,
    include_reports: bool = True,
) -> list[dict]:
    items = _all(c, "creator-item")
    if creator_id is not None:
        items = [i for i in items if i["creatorId"] == creator_id]
    results = []
    for item in items:
        versions = _versions_of(c, item["id"])
        if status is not None:
            if status == "pending":
                has_pending_ver = any(v["status"] == "pending" for v in versions)
                if item["status"] == "suspended" or (item["status"] != "pending" and not has_pending_ver):
                    continue
            elif item["status"] != status:
                continue
        results.append(item_detail(c, item, include_reports=include_reports, versions=versions))
    return results


def review_version(
    c,
    reviewer_id: str,
    item_id: str,
    version: int,
    body: ReviewDecision,
    *,
    request_founder_id: str | None = None,
) -> dict:
    item = get_item(c, item_id)
    if item is None:
        raise HTTPException(404, "CREATOR_ITEM_NOT_FOUND")
    ver = get_version(c, item_id, version)
    if ver is None:
        raise HTTPException(404, "CREATOR_VERSION_NOT_FOUND")
    if linked_founder_ids(reviewer_id, request_founder_id) & {item["creatorId"], ver["submittedBy"]}:
        raise HTTPException(403, "SELF_REVIEW_FORBIDDEN")
    if item["status"] == "suspended":
        raise HTTPException(409, "CREATOR_ITEM_SUSPENDED")
    if ver["status"] != "pending":
        raise HTTPException(409, "VERSION_ALREADY_REVIEWED")
    pub_ver = item.get("publishedVersion") or 0
    if body.decision == "approved" and version <= pub_ver:
        raise HTTPException(409, "VERSION_SUPERSEDED")

    at = _now()
    ver["status"] = body.decision
    ver["reviewedBy"] = reviewer_id
    ver["reviewedAt"] = at
    ver["reviewNote"] = body.note or None
    _save_version(c, item_id, ver)

    item["updatedAt"] = at
    if body.decision == "approved":
        item["publishedVersion"] = version
        item["title"] = ver["title"]
        item["description"] = ver["description"]
        item["source"] = ver["source"]
        item["license"] = ver["license"]
        item["price"] = ver["price"]
        item["status"] = "approved"
    elif not item.get("publishedVersion"):
        item["status"] = "rejected"
    put(c, SITE, "creator-item", item_id, item)
    return item_detail(c, item)


def suspend_item(c, reviewer_id: str, item_id: str, reason: str) -> dict:
    item = get_item(c, item_id)
    if item is None:
        raise HTTPException(404, "CREATOR_ITEM_NOT_FOUND")
    at = _now()
    item["status"] = "suspended"
    item["suspendReason"] = reason
    item["suspendedBy"] = reviewer_id
    item["updatedAt"] = at
    put(c, SITE, "creator-item", item_id, item)
    return item_detail(c, item)


def submit_report(c, reporter_id: str, item_id: str, body: ReportInput, idempotency_key: str) -> dict:
    from packages import marketplace as market

    if item_id not in market.CATALOG and get_item(c, item_id) is None:
        raise HTTPException(404, "MARKET_ITEM_UNAVAILABLE")

    payload = {"itemId": item_id, **body.model_dump()}

    def create(new_id: str) -> str:
        report_id = f"rep_{new_id[:12]}"
        at = _now()
        record = {
            "id": report_id,
            "itemId": item_id,
            "reporterId": reporter_id,
            "reason": body.reason,
            "detail": body.detail,
            "status": "open",
            "resolutionNote": None,
            "resolvedBy": None,
            "createdAt": at,
            "resolvedAt": None,
        }
        put(c, SITE, "creator-report", f"{item_id}:{report_id}", record)
        return report_id

    report_id = once(c, reporter_id, "creator-report", idempotency_key, payload, create)
    return get(c, SITE, "creator-report", f"{item_id}:{report_id}")


def list_reports(c, *, status: str | None = None) -> list[dict]:
    items = _all(c, "creator-report")
    if status is not None:
        items = [r for r in items if r["status"] == status]
    return items


def resolve_report(c, reviewer_id: str, item_id: str, report_id: str, body: ReportResolution) -> dict:
    key = f"{item_id}:{report_id}"
    record = get(c, SITE, "creator-report", key)
    if record is None:
        raise HTTPException(404, "CREATOR_REPORT_NOT_FOUND")
    if record["status"] != "open":
        raise HTTPException(409, "REPORT_ALREADY_CLOSED")
    at = _now()
    record["status"] = body.status
    record["resolutionNote"] = body.note or None
    record["resolvedBy"] = reviewer_id
    record["resolvedAt"] = at
    put(c, SITE, "creator-report", key, record)
    if body.suspend and get_item(c, item_id) is not None:
        suspend_item(c, reviewer_id, item_id, body.note or f"신고 처리({report_id})")
    return record


def submit_appeal(c, creator_id: str, item_id: str, body: AppealInput) -> dict:
    item = get_item(c, item_id)
    if item is None:
        raise HTTPException(404, "CREATOR_ITEM_NOT_FOUND")
    if item["creatorId"] != creator_id:
        raise HTTPException(403, "CREATOR_OWNERSHIP_REQUIRED")
    if item["status"] not in ("rejected", "suspended"):
        raise HTTPException(409, "APPEAL_NOT_ALLOWED")
    existing = [a for a in _all(c, "creator-appeal") if a["itemId"] == item_id and a["status"] == "open"]
    if existing:
        raise HTTPException(409, "APPEAL_ALREADY_OPEN")
    appeal_id = f"apl_{uuid4().hex[:12]}"
    at = _now()
    record = {
        "id": appeal_id,
        "itemId": item_id,
        "creatorId": creator_id,
        "reason": body.reason,
        "status": "open",
        "decisionNote": None,
        "decidedBy": None,
        "createdAt": at,
        "decidedAt": None,
    }
    put(c, SITE, "creator-appeal", f"{item_id}:{appeal_id}", record)
    return record


def list_appeals(c, *, status: str | None = None) -> list[dict]:
    items = _all(c, "creator-appeal")
    if status is not None:
        items = [a for a in items if a["status"] == status]
    return items


def decide_appeal(
    c,
    reviewer_id: str,
    item_id: str,
    appeal_id: str,
    body: AppealDecision,
    *,
    request_founder_id: str | None = None,
) -> dict:
    key = f"{item_id}:{appeal_id}"
    record = get(c, SITE, "creator-appeal", key)
    if record is None:
        raise HTTPException(404, "CREATOR_APPEAL_NOT_FOUND")
    item = get_item(c, item_id)
    if item is None:
        raise HTTPException(404, "CREATOR_ITEM_NOT_FOUND")
    if item["creatorId"] in linked_founder_ids(reviewer_id, request_founder_id):
        raise HTTPException(403, "SELF_REVIEW_FORBIDDEN")
    if record["status"] != "open":
        raise HTTPException(409, "APPEAL_ALREADY_CLOSED")
    at = _now()
    record["status"] = body.decision
    record["decisionNote"] = body.note
    record["decidedBy"] = reviewer_id
    record["decidedAt"] = at
    put(c, SITE, "creator-appeal", key, record)
    if body.decision == "upheld":
        item["suspendReason"] = None
        if item.get("publishedVersion"):
            item["status"] = "approved"
        else:
            item["status"] = "pending"
            ver = get_version(c, item_id, item["currentVersion"])
            if ver is not None and ver["status"] == "rejected":
                ver["status"] = "pending"
                _save_version(c, item_id, ver)
        item["updatedAt"] = at
        put(c, SITE, "creator-item", item_id, item)
    return record
