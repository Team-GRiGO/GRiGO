"""External creator marketplace submissions, versioned review, reports, suspension, and appeals (#193).

All state lives in records(site='marketplace') so it works identically on SQLite and RDS PostgreSQL
under grigo_web_control without requiring extra DDL.
"""

import json
import logging
import re
import unicodedata
from datetime import UTC, datetime
from os import getenv
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, model_validator

from packages import admin_cognito
from packages.local import PostgresConnection, get, once, put
from packages.sitespec import Landing, Strict

LOG = logging.getLogger(__name__)
SITE = "marketplace"
MAX_ITEMS_PER_CREATOR = 50
MAX_VERSIONS_PER_ITEM = 50
MAX_ACTIVE_SUSPENSIONS = 50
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


def _is_reserved_official(text: str) -> bool:
    normalized = unicodedata.normalize("NFKC", text)
    compact = "".join(
        ch for ch in normalized if not ch.isspace() and unicodedata.category(ch) != "Cf"
    )
    return compact.lower() == _RESERVED_AUTHOR


def linked_founder_ids(reviewer_id: str, request_founder_id: str | None = None) -> set[str]:
    """Return founder IDs owned by this operator (direct ID, current founder cookie, or GRIGO_ADMIN_FOUNDER_LINKS).

    Under Cognito operator auth (where operator sub differs from founder UUID), each reviewing
    operator must appear in GRIGO_ADMIN_FOUNDER_LINKS (empty RHS allowed for operators with no
    founder account, e.g. `ops-sub=`) so self-review checks cannot be silently bypassed.
    """
    ids = {reviewer_id}
    if request_founder_id:
        ids.add(request_founder_id)
    raw = getenv("GRIGO_ADMIN_FOUNDER_LINKS", "")
    matched = False
    for entry in raw.split(","):
        op_id, sep, founders = entry.partition("=")
        if not sep or op_id.strip() != reviewer_id:
            continue
        matched = True
        for fid in founders.split("|"):
            fid = fid.strip()
            if fid:
                ids.add(fid)
    if not matched:
        if admin_cognito.enabled():
            raise HTTPException(503, "OPERATOR_FOUNDER_LINK_REQUIRED")
        LOG.warning("CREATOR_SELF_REVIEW_UNLINKED operator=%s", reviewer_id)
    return ids


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def assert_plain_text(value: str, *, min_length: int = 0) -> str:
    if _CONTROL_CHARS.search(value):
        raise ValueError("control characters are not allowed")
    cleaned = value.strip()
    if min_length and len(cleaned) < min_length:
        raise ValueError(f"text must be at least {min_length} characters")
    return cleaned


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
        if _is_reserved_official(self.author):
            raise ValueError("reserved official team author name")
        if _is_reserved_official(self.source):
            raise ValueError("reserved official team source name")
        if self.kind == "template":
            if self.spec is None or self.content is not None:
                raise ValueError("template requires spec and must not include content")
            if self.spec.links is not None:
                raise ValueError("page links are not supported in creator templates")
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
        if _is_reserved_official(self.source):
            raise ValueError("reserved official team source name")
        if self.spec is not None:
            if self.spec.links is not None:
                raise ValueError("page links are not supported in creator templates")
            assert_safe_tree(self.spec.model_dump(exclude_none=True))
        if self.content is not None:
            self.content = assert_safe_text(self.content)
        return self


class ReviewDecision(Strict):
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def validate_note(self):
        self.note = assert_plain_text(self.note) if self.note else ""
        if self.decision == "rejected" and not self.note:
            raise ValueError("rejection requires a review note")
        return self


class SuspendInput(Strict):
    reason: str = Field(min_length=5, max_length=500)

    @model_validator(mode="after")
    def validate_reason(self):
        self.reason = assert_plain_text(self.reason, min_length=5)
        return self


class ReportInput(Strict):
    reason: ReportReason
    detail: str = Field(min_length=5, max_length=500)

    @model_validator(mode="after")
    def validate_detail(self):
        self.detail = assert_plain_text(self.detail, min_length=5)
        return self


class ReportResolution(Strict):
    status: Literal["resolved", "dismissed"]
    note: str = Field(default="", max_length=500)
    suspend: bool = False

    @model_validator(mode="after")
    def validate_resolution(self):
        self.note = assert_plain_text(self.note) if self.note else ""
        if self.suspend and self.status != "resolved":
            raise ValueError("suspend requires status='resolved'")
        return self


class AppealInput(Strict):
    reason: str = Field(min_length=5, max_length=1000)
    version: int | None = Field(default=None, ge=1)
    suspendId: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def validate_reason(self):
        self.reason = assert_plain_text(self.reason, min_length=5)
        if self.version is not None and self.suspendId is not None:
            raise ValueError("cannot specify both version and suspendId")
        return self


class AppealDecision(Strict):
    decision: Literal["upheld", "denied"]
    note: str = Field(min_length=2, max_length=500)

    @model_validator(mode="after")
    def validate_note(self):
        self.note = assert_plain_text(self.note, min_length=2)
        return self


def _json_field_sql(c, field: str) -> str:
    if isinstance(c, PostgresConnection):
        return f"(data::jsonb)->>'{field}'"
    return f"json_extract(data, '$.{field}')"


def _all(c, kind: str) -> list[dict]:
    rows = c.execute(
        "SELECT data FROM records WHERE site=? AND kind=? ORDER BY id",
        (SITE, kind),
    ).fetchall()
    return [json.loads(row[0]) for row in rows]


def _list_records(
    c, kind: str, *, status: str | None = None, limit: int = 50, offset: int = 0
) -> list[dict]:
    if status is not None:
        expr = _json_field_sql(c, "status")
        rows = c.execute(
            f"SELECT data FROM records WHERE site=? AND kind=? AND {expr}=? "
            "ORDER BY id LIMIT ? OFFSET ?",
            (SITE, kind, status, limit, offset),
        ).fetchall()
    else:
        rows = c.execute(
            "SELECT data FROM records WHERE site=? AND kind=? ORDER BY id LIMIT ? OFFSET ?",
            (SITE, kind, limit, offset),
        ).fetchall()
    return [json.loads(row[0]) for row in rows]


def _versions_of(c, item_id: str, *, include_content: bool = True) -> list[dict]:
    if include_content:
        col = "data"
    elif isinstance(c, PostgresConnection):
        col = "((data::jsonb) - 'spec' - 'content')::text"
    else:
        col = "json_remove(data, '$.spec', '$.content')"
    rows = c.execute(
        f"SELECT {col} FROM records WHERE site=? AND kind='creator-version' AND id>=? AND id<? ORDER BY id",
        (SITE, f"{item_id}:v", f"{item_id}:w"),
    ).fetchall()
    versions = [json.loads(row[0]) for row in rows]
    versions.sort(key=lambda v: v["version"])
    return versions


def _appeals_of(c, item_id: str) -> list[dict]:
    rows = c.execute(
        "SELECT data FROM records WHERE site=? AND kind='creator-appeal' AND id>=? AND id<? ORDER BY id",
        (SITE, f"{item_id}:", f"{item_id};"),
    ).fetchall()
    return [json.loads(row[0]) for row in rows]


def _reports_of(c, item_id: str, *, limit: int = 50) -> list[dict]:
    rows = c.execute(
        "SELECT data FROM records WHERE site=? AND kind='creator-report' AND id>=? AND id<? "
        "ORDER BY id LIMIT ?",
        (SITE, f"{item_id}:", f"{item_id};", limit),
    ).fetchall()
    return [json.loads(row[0]) for row in rows]


def get_item(c, item_id: str) -> dict | None:
    return get(c, SITE, "creator-item", item_id)


def get_version(c, item_id: str, version: int) -> dict | None:
    return get(c, SITE, "creator-version", f"{item_id}:v{version:06d}")


def _save_version(c, item_id: str, record: dict) -> None:
    put(c, SITE, "creator-version", f"{item_id}:v{record['version']:06d}", record)


def _version_view(ver: dict, *, public_view: bool = False, include_content: bool = True) -> dict:
    omit: set[str] = set()
    if public_view:
        omit.update({"reviewedBy", "submittedBy"})
    if not include_content:
        omit.update({"spec", "content"})
    return {k: v for k, v in ver.items() if k not in omit} if omit else dict(ver)


def _creator_appeal_view(appeal: dict) -> dict:
    return {k: v for k, v in appeal.items() if k != "decidedBy"}


def _reporter_report_view(record: dict) -> dict:
    return {
        "id": record["id"],
        "itemId": record["itemId"],
        "reason": record["reason"],
        "detail": record["detail"],
        "status": record["status"],
        "createdAt": record["createdAt"],
    }


def item_detail(
    c,
    item: dict,
    *,
    include_reports: bool = True,
    public_view: bool = False,
    include_content: bool = True,
    versions: list[dict] | None = None,
    appeals: list[dict] | None = None,
    reports: list[dict] | None = None,
) -> dict:
    item_id = item["id"]
    ver_list = (
        versions if versions is not None else _versions_of(c, item_id, include_content=include_content)
    )
    appeal_list = appeals if appeals is not None else _appeals_of(c, item_id)
    formatted_versions = [
        _version_view(v, public_view=public_view, include_content=include_content)
        for v in ver_list
    ]
    if public_view:
        base = {k: v for k, v in item.items() if k != "suspendedBy"}
        if "activeSuspensions" in base:
            base["activeSuspensions"] = [
                {k: v for k, v in s.items() if k != "suspendedBy"}
                for s in base["activeSuspensions"]
            ]
        return {
            **base,
            "versions": formatted_versions,
            "appeals": [_creator_appeal_view(a) for a in appeal_list],
        }
    detail = {**item, "versions": formatted_versions, "appeals": appeal_list}
    if include_reports:
        detail["reports"] = reports if reports is not None else _reports_of(c, item_id)
    return detail


def get_submission_detail(
    c,
    item_id: str,
    *,
    creator_id: str | None = None,
    include_reports: bool = True,
    public_view: bool = False,
) -> dict:
    item = get_item(c, item_id)
    if item is None:
        raise HTTPException(404, "CREATOR_ITEM_NOT_FOUND")
    if creator_id is not None and item["creatorId"] != creator_id:
        raise HTTPException(403, "CREATOR_OWNERSHIP_REQUIRED")
    return item_detail(
        c,
        item,
        include_reports=include_reports,
        public_view=public_view,
        include_content=True,
    )


def get_version_detail(
    c,
    item_id: str,
    version: int,
    *,
    creator_id: str | None = None,
    public_view: bool = False,
) -> dict:
    item = get_item(c, item_id)
    if item is None:
        raise HTTPException(404, "CREATOR_ITEM_NOT_FOUND")
    if creator_id is not None and item["creatorId"] != creator_id:
        raise HTTPException(403, "CREATOR_OWNERSHIP_REQUIRED")
    ver = get_version(c, item_id, version)
    if ver is None:
        raise HTTPException(404, "CREATOR_VERSION_NOT_FOUND")
    return _version_view(ver, public_view=public_view, include_content=True)


def _derived_modules(spec: dict | None) -> list[str]:
    if isinstance(spec, dict) and spec.get("form"):
        return ["forms"]
    return []


def _published_dict(item: dict, ver: dict) -> dict:
    result = {
        "id": item["id"],
        "version": ver["version"],
        "kind": item["kind"],
        "title": ver["title"],
        "description": ver["description"],
        "author": item["author"],
        "source": ver["source"],
        "license": ver["license"],
        "price": ver["price"],
        "modules": _derived_modules(ver.get("spec")),
    }
    if ver.get("spec") is not None:
        result["spec"] = ver["spec"]
    if ver.get("content") is not None:
        result["content"] = ver["content"]
    return result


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
    return _published_dict(item, ver)


def published_items(c, *, limit: int = 50, offset: int = 0) -> list[dict]:
    """Return a paginated slice of published creator items (newest approval first) with batched version lookup."""
    if limit <= 0:
        return []
    status_expr = _json_field_sql(c, "status")
    pub_expr = _json_field_sql(c, "publishedVersion")
    pub_at_expr = _json_field_sql(c, "publishedAt")
    updated_expr = _json_field_sql(c, "updatedAt")
    rows = c.execute(
        f"SELECT data FROM records WHERE site=? AND kind='creator-item' "
        f"AND {status_expr}!='suspended' AND {pub_expr} IS NOT NULL "
        f"ORDER BY COALESCE({pub_at_expr}, {updated_expr}, '') DESC, id ASC LIMIT ? OFFSET ?",
        (SITE, limit, offset),
    ).fetchall()
    if not rows:
        return []
    items = [json.loads(row[0]) for row in rows]
    ver_keys = [f"{item['id']}:v{item['publishedVersion']:06d}" for item in items]
    placeholders = ",".join("?" for _ in ver_keys)
    ver_rows = c.execute(
        f"SELECT id, data FROM records WHERE site=? AND kind='creator-version' "
        f"AND id IN ({placeholders})",
        (SITE, *ver_keys),
    ).fetchall()
    ver_by_key = {row[0]: json.loads(row[1]) for row in ver_rows}
    result = []
    for item, vkey in zip(items, ver_keys):
        ver = ver_by_key.get(vkey)
        if ver is not None and ver["status"] == "approved":
            result.append(_published_dict(item, ver))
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
        creator_expr = _json_field_sql(c, "creatorId")
        owned = c.execute(
            f"SELECT COUNT(*) FROM records WHERE site=? AND kind='creator-item' AND {creator_expr}=?",
            (SITE, creator_id),
        ).fetchone()[0]
        if owned >= MAX_ITEMS_PER_CREATOR:
            raise HTTPException(409, "CREATOR_ITEM_LIMIT")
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
            "publishedAt": None,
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
    return item_detail(c, get_item(c, item_id), include_reports=False, public_view=True)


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
        if item["currentVersion"] >= MAX_VERSIONS_PER_ITEM:
            raise HTTPException(409, "CREATOR_VERSION_LIMIT")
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
    return item_detail(c, get_item(c, item_id), include_reports=False, public_view=True)


def list_submissions(
    c,
    *,
    creator_id: str | None = None,
    status: str | None = None,
    include_reports: bool = True,
    public_view: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    if status == "pending":
        status_expr = _json_field_sql(c, "status")
        submitted_expr = _json_field_sql(c, "submittedAt")
        ver_rows = c.execute(
            f"SELECT id, {submitted_expr} FROM records "
            f"WHERE site=? AND kind='creator-version' AND {status_expr}=?",
            (SITE, "pending"),
        ).fetchall()
        earliest_pending: dict[str, str] = {}
        for ver_id, submitted_at in ver_rows:
            item_id = ver_id.partition(":v")[0]
            ts = submitted_at or ""
            if item_id not in earliest_pending or ts < earliest_pending[item_id]:
                earliest_pending[item_id] = ts
        if not earliest_pending:
            return []
        pending_item_ids = list(earliest_pending.keys())
        placeholders = ",".join("?" for _ in pending_item_ids)
        where = [
            "site=?",
            "kind='creator-item'",
            f"id IN ({placeholders})",
            f"{status_expr}!='suspended'",
        ]
        params: list = [SITE, *pending_item_ids]
        if creator_id is not None:
            where.append(f"{_json_field_sql(c, 'creatorId')}=?")
            params.append(creator_id)
        rows = c.execute(
            f"SELECT data FROM records WHERE {' AND '.join(where)}",
            tuple(params),
        ).fetchall()
        matched = [json.loads(row[0]) for row in rows]
        matched.sort(key=lambda item: (earliest_pending.get(item["id"], item["createdAt"]), item["id"]))
        items = matched[offset : offset + limit]
    else:
        where = ["site=?", "kind='creator-item'"]
        params = [SITE]
        if creator_id is not None:
            where.append(f"{_json_field_sql(c, 'creatorId')}=?")
            params.append(creator_id)
        if status is not None:
            where.append(f"{_json_field_sql(c, 'status')}=?")
            params.append(status)
        created_expr = _json_field_sql(c, "createdAt")
        params.extend([limit, offset])
        rows = c.execute(
            f"SELECT data FROM records WHERE {' AND '.join(where)} "
            f"ORDER BY COALESCE({created_expr}, '') DESC, id ASC LIMIT ? OFFSET ?",
            tuple(params),
        ).fetchall()
        items = [json.loads(row[0]) for row in rows]

    return [
        item_detail(
            c,
            item,
            include_reports=include_reports,
            public_view=public_view,
            include_content=False,
        )
        for item in items
    ]


def _unpublished_status(c, item_id: str) -> str:
    return "pending" if any(v["status"] == "pending" for v in _versions_of(c, item_id)) else "rejected"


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
    if ver["status"] == "superseded":
        raise HTTPException(409, "VERSION_SUPERSEDED")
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
        for other in _versions_of(c, item_id):
            if other["version"] < version and other["status"] == "pending":
                other["status"] = "superseded"
                _save_version(c, item_id, other)
        item["publishedVersion"] = version
        item["publishedAt"] = at
        item["title"] = ver["title"]
        item["description"] = ver["description"]
        item["source"] = ver["source"]
        item["license"] = ver["license"]
        item["price"] = ver["price"]
        item["status"] = "approved"
    elif not item.get("publishedVersion"):
        item["status"] = _unpublished_status(c, item_id)
    put(c, SITE, "creator-item", item_id, item)
    return item_detail(c, item)


def _active_suspensions(item: dict) -> list[dict]:
    active = item.get("activeSuspensions")
    if isinstance(active, list):
        return list(active)
    if item.get("status") == "suspended" and item.get("suspendId"):
        return [
            {
                "id": item["suspendId"],
                "reason": item.get("suspendReason"),
                "suspendedBy": item.get("suspendedBy"),
                "createdAt": item.get("updatedAt"),
            }
        ]
    return []


def suspend_item(
    c,
    reviewer_id: str,
    item_id: str,
    reason: str,
    *,
    request_founder_id: str | None = None,
) -> dict:
    item = get_item(c, item_id)
    if item is None:
        raise HTTPException(404, "CREATOR_ITEM_NOT_FOUND")
    if item["creatorId"] in linked_founder_ids(reviewer_id, request_founder_id):
        raise HTTPException(403, "SELF_REVIEW_FORBIDDEN")
    suspensions = _active_suspensions(item)
    if len(suspensions) >= MAX_ACTIVE_SUSPENSIONS:
        raise HTTPException(409, "CREATOR_SUSPENSION_LIMIT")
    at = _now()
    suspend_id = f"susp_{uuid4().hex[:12]}"
    suspensions.append(
        {
            "id": suspend_id,
            "reason": reason,
            "suspendedBy": reviewer_id,
            "createdAt": at,
        }
    )
    item["status"] = "suspended"
    item["activeSuspensions"] = suspensions
    item["suspendId"] = suspend_id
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
        open_key = f"{item_id}:{reporter_id}"
        existing_open = get(c, SITE, "creator-report-open", open_key)
        if existing_open is not None:
            existing_rec = get(c, SITE, "creator-report", f"{item_id}:{existing_open['reportId']}")
            if existing_rec is not None and existing_rec["status"] == "open":
                raise HTTPException(409, "REPORT_ALREADY_OPEN")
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
        put(c, SITE, "creator-report-open", open_key, {"reportId": report_id})
        return report_id

    report_id = once(c, reporter_id, "creator-report", idempotency_key, payload, create)
    return _reporter_report_view(get(c, SITE, "creator-report", f"{item_id}:{report_id}"))


def list_reports(c, *, status: str | None = None, limit: int = 50, offset: int = 0) -> list[dict]:
    return _list_records(c, "creator-report", status=status, limit=limit, offset=offset)


def resolve_report(
    c,
    reviewer_id: str,
    item_id: str,
    report_id: str,
    body: ReportResolution,
    *,
    request_founder_id: str | None = None,
) -> dict:
    key = f"{item_id}:{report_id}"
    record = get(c, SITE, "creator-report", key)
    if record is None:
        raise HTTPException(404, "CREATOR_REPORT_NOT_FOUND")
    item = get_item(c, item_id)
    if item is not None and item["creatorId"] in linked_founder_ids(reviewer_id, request_founder_id):
        raise HTTPException(403, "SELF_REVIEW_FORBIDDEN")
    if body.suspend and item is None:
        raise HTTPException(409, "CATALOG_ITEM_CANNOT_SUSPEND")
    if record["status"] != "open":
        raise HTTPException(409, "REPORT_ALREADY_CLOSED")
    at = _now()
    record["status"] = body.status
    record["resolutionNote"] = body.note or None
    record["resolvedBy"] = reviewer_id
    record["resolvedAt"] = at
    put(c, SITE, "creator-report", key, record)
    c.execute(
        "DELETE FROM records WHERE site=? AND kind=? AND id=?",
        (SITE, "creator-report-open", f"{item_id}:{record['reporterId']}"),
    )
    if body.suspend and item is not None:
        suspend_item(
            c,
            reviewer_id,
            item_id,
            body.note or f"신고 처리({report_id})",
            request_founder_id=request_founder_id,
        )
    return record


def submit_appeal(c, creator_id: str, item_id: str, body: AppealInput) -> dict:
    item = get_item(c, item_id)
    if item is None:
        raise HTTPException(404, "CREATOR_ITEM_NOT_FOUND")
    if item["creatorId"] != creator_id:
        raise HTTPException(403, "CREATOR_OWNERSHIP_REQUIRED")

    if body.version is not None:
        ver = get_version(c, item_id, body.version)
        if ver is None or ver["status"] != "rejected":
            raise HTTPException(409, "APPEAL_NOT_ALLOWED")
        if body.version <= (item.get("publishedVersion") or 0):
            raise HTTPException(409, "VERSION_SUPERSEDED")
        target = "rejection"
        target_version = body.version
        target_suspend_id = None
    elif body.suspendId is not None:
        suspensions = _active_suspensions(item)
        if item["status"] != "suspended" or body.suspendId not in {s["id"] for s in suspensions}:
            raise HTTPException(409, "APPEAL_NOT_ALLOWED")
        target = "suspension"
        target_version = None
        target_suspend_id = body.suspendId
    elif item["status"] == "suspended":
        suspensions = _active_suspensions(item)
        target = "suspension"
        target_version = None
        target_suspend_id = suspensions[-1]["id"] if suspensions else item.get("suspendId")
    else:
        ver = get_version(c, item_id, item["currentVersion"])
        if ver is None or ver["status"] != "rejected":
            raise HTTPException(409, "APPEAL_NOT_ALLOWED")
        if ver["version"] <= (item.get("publishedVersion") or 0):
            raise HTTPException(409, "VERSION_SUPERSEDED")
        target = "rejection"
        target_version = ver["version"]
        target_suspend_id = None

    existing = [
        a
        for a in _appeals_of(c, item_id)
        if a["status"] == "open"
        and a.get("target") == target
        and a.get("version") == target_version
        and a.get("suspendId") == target_suspend_id
    ]
    if existing:
        raise HTTPException(409, "APPEAL_ALREADY_OPEN")
    appeal_id = f"apl_{uuid4().hex[:12]}"
    at = _now()
    record = {
        "id": appeal_id,
        "itemId": item_id,
        "creatorId": creator_id,
        "target": target,
        "version": target_version,
        "suspendId": target_suspend_id,
        "reason": body.reason,
        "status": "open",
        "decisionNote": None,
        "decidedBy": None,
        "createdAt": at,
        "decidedAt": None,
    }
    put(c, SITE, "creator-appeal", f"{item_id}:{appeal_id}", record)
    return _creator_appeal_view(record)


def list_appeals(c, *, status: str | None = None, limit: int = 50, offset: int = 0) -> list[dict]:
    return _list_records(c, "creator-appeal", status=status, limit=limit, offset=offset)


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
    restored = False
    if body.decision == "upheld":
        target = record.get("target")
        if target == "suspension":
            if item["status"] == "suspended":
                suspensions = _active_suspensions(item)
                target_sid = record.get("suspendId")
                remaining = [s for s in suspensions if s["id"] != target_sid]
                if len(remaining) < len(suspensions):
                    item["activeSuspensions"] = remaining
                    if remaining:
                        latest_susp = remaining[-1]
                        item["suspendId"] = latest_susp["id"]
                        item["suspendReason"] = latest_susp["reason"]
                        item["suspendedBy"] = latest_susp.get("suspendedBy")
                    else:
                        item["suspendId"] = None
                        item["suspendReason"] = None
                        item["suspendedBy"] = None
                        item["status"] = (
                            "approved"
                            if item.get("publishedVersion")
                            else _unpublished_status(c, item_id)
                        )
                        restored = True
                    item["updatedAt"] = at
                    put(c, SITE, "creator-item", item_id, item)
        else:
            target_ver_num = record.get("version") or item["currentVersion"]
            ver = get_version(c, item_id, target_ver_num)
            if ver is not None and ver["status"] == "rejected":
                pub_ver = item.get("publishedVersion") or 0
                if target_ver_num <= pub_ver:
                    ver["status"] = "superseded"
                else:
                    ver["status"] = "pending"
                    restored = True
                _save_version(c, item_id, ver)
            if item["status"] == "rejected" and not item.get("publishedVersion"):
                item["status"] = "pending"
                item["updatedAt"] = at
                put(c, SITE, "creator-item", item_id, item)
    record["restored"] = restored
    record["itemStatus"] = item["status"]
    put(c, SITE, "creator-appeal", key, record)
    return record
