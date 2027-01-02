"""The voice module: visitor surveys and reviews, automatic redaction, and founder approval.

Raw payloads stay in voice_entries for the site founder only. Never send raw text to logs,
analytics events, or unapproved AI prompts. Approved de-identified aggregates (B12) are served
from voice_refinements joined with moderation='approved'.
"""

import hashlib
import json
import logging
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, model_validator

from packages import modules
from packages.forms import stamp
from packages.sitespec import SECRETS, Strict, plain
from packages.visits import KST, live_page

MODULE = "voice"  # also its settings key and, in capitals, its GRIGO_ setting
DAILY_ENTRIES = 300
PAGE_SIZE = 50
MAX_TAGS = 8
MAX_QUESTIONS = 8
MAX_OPTIONS = 6
MAX_COMMENT = 1000
MAX_TEXT = 100
MAX_SUMMARY = 300

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_QUESTION_ID = re.compile(r"^[a-z0-9_-]{1,32}$")
_FORBIDDEN_LABEL = re.compile(
    r"주민등록|주민번호|여권번호|면허증번호|외국인등록번호|비밀번호|패스워드|password|카드번호|계좌번호|cvc|cvv",
    re.IGNORECASE,
)

# Rule-based de-identification patterns for phase-1 automatic refinement.
_EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_URL_RE = re.compile(
    r"(?:https?://|www\.)[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+|"
    r"(?<![@A-Za-z0-9_])(?:[a-z0-9-]+\.)+(?:com|net|org|kr|co\.kr|io|me|site|app|gg|ly|link)"
    r"(?:/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]*)?(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?82[\s.\-–()/·_]{0,3}0?|0)\d{1,3}[\s.\-–()/·_]{0,3}\d{3,4}[\s.\-–()/·_]{0,3}\d{4}(?!\d)"
)
_RRN_SPACED_RE = re.compile(r"(?<!\d)\d{6}[\s.\-–()/·_]{1,3}\d{7}(?!\d)")
_ACCOUNT_SPACED_RE = re.compile(r"(?<!\d)\d{3,4}[\s.\-–()/·_]{1,3}\d{2,4}[\s.\-–()/·_]{1,3}\d{4,7}(?!\d)")
_CARD_SPACED_RE = re.compile(r"(?<!\d)\d{4}(?:[\s.\-–()/·_]{1,3}\d{4}){3}(?!\d)")
_LONG_DIGITS_RE = re.compile(r"(?<!\d)\d(?:[.\-–()/·_]{0,2}\d){9,}(?!\d)")

log = logging.getLogger(__name__)


def _check_safe_label(text: str, *, allow_empty: bool = False) -> str:
    if _CONTROL_CHARS.search(text) or "<" in text or ">" in text:
        raise ValueError("invalid characters are not allowed")
    cleaned = text.strip()
    if not cleaned and not allow_empty:
        raise ValueError("value cannot be empty")
    compact = re.sub(r"\s+", "", cleaned)
    if compact and (SECRETS.search(compact) or _FORBIDDEN_LABEL.search(compact)):
        raise ValueError("sensitive personal information field is not allowed")
    return cleaned


class VoiceQuestion(Strict):
    id: str = Field(min_length=1, max_length=32)
    type: str = Field(pattern=r"^(rating|choice|text|long)$")
    label: plain(80)
    required: bool = True
    options: list[plain(40)] | None = None

    @model_validator(mode="after")
    def validate_question(self):
        if not _QUESTION_ID.fullmatch(self.id):
            raise ValueError("question id must use lowercase letters, digits, '-' or '_'")
        if self.id == "consent":
            raise ValueError("question id 'consent' is reserved")
        _check_safe_label(self.label)
        if self.type == "choice":
            if not self.options or not (2 <= len(self.options) <= MAX_OPTIONS):
                raise ValueError(f"choice question requires 2 to {MAX_OPTIONS} options")
            if len(set(self.options)) != len(self.options):
                raise ValueError("choice options must be unique")
        elif self.options is not None:
            raise ValueError("options are only allowed for choice questions")
        return self


class ReviewConfig(Strict):
    enabled: bool = False
    prompt: str = Field(default="", max_length=120)
    tags: list[plain(30)] = Field(default_factory=list, max_length=MAX_TAGS)
    requireComment: bool = False

    @model_validator(mode="after")
    def validate_tags(self):
        self.prompt = _check_safe_label(self.prompt, allow_empty=True)
        if len(set(self.tags)) != len(self.tags):
            raise ValueError("review tags must be unique")
        return self


class SurveyConfig(Strict):
    enabled: bool = False
    title: str = Field(default="", max_length=80)
    questions: list[VoiceQuestion] = Field(default_factory=list, max_length=MAX_QUESTIONS)

    @model_validator(mode="after")
    def validate_survey(self):
        self.title = _check_safe_label(self.title, allow_empty=True)
        ids = [q.id for q in self.questions]
        if len(set(ids)) != len(ids):
            raise ValueError("question ids must be unique")
        if self.enabled and not self.questions:
            raise ValueError("enabled survey requires at least one question")
        return self


class VoiceConfig(Strict):
    review: ReviewConfig = Field(default_factory=ReviewConfig)
    survey: SurveyConfig = Field(default_factory=SurveyConfig)
    consentPurpose: plain(200)

    @model_validator(mode="after")
    def validate_any_enabled(self):
        if not (self.review.enabled or self.survey.enabled):
            raise ValueError("enable at least review or survey")
        return self


class VoiceSubmission(Strict):
    kind: str = Field(pattern=r"^(review|survey)$")
    voiceVersion: str = Field(min_length=1, max_length=32)
    rating: int | None = Field(default=None, ge=1, le=5)
    comment: str | None = None
    tags: list[str] = Field(default_factory=list)
    answers: dict[str, str | int] = Field(default_factory=dict)
    consent: bool


def enabled():
    return modules.enabled(MODULE)


def accepting(conn, site):
    return modules.accepting(conn, MODULE, site)


def voice_version(config: dict) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:16]


def survey_version(config: dict) -> str | None:
    questions = (config.get("survey") or {}).get("questions") or []
    if not questions:
        return None
    return hashlib.sha256(json.dumps(questions, sort_keys=True).encode()).hexdigest()[:16]


def get_config(conn, site) -> dict | None:
    from packages.local import get

    return get(conn, site, MODULE, "config")


def save_config(conn, site, body: VoiceConfig) -> dict:
    from packages.local import put

    dumped = body.model_dump(exclude_none=True)
    put(conn, site, MODULE, "config", dumped)
    return {
        "open": accepting(conn, site),
        "voiceVersion": voice_version(dumped),
        "config": dumped,
    }


def settings(conn, site) -> dict:
    cfg = get_config(conn, site)
    return {
        "open": accepting(conn, site) if cfg else False,
        "voiceVersion": voice_version(cfg) if cfg else None,
        "config": cfg,
    }


def set_open(conn, site, on: bool):
    if on and not get_config(conn, site):
        raise HTTPException(409, "VOICE_NOT_CONFIGURED")
    modules.set_open(conn, MODULE, site, on)


@contextmanager
def voice_store(scope="control"):
    with modules.store(scope) as conn:
        if os.getenv("GRIGO_STORAGE") == "rds":
            yield conn
            return
        conn.execute(
            """CREATE TABLE IF NOT EXISTS voice_entries (
                site TEXT, id TEXT, request_key TEXT, digest TEXT, created TEXT,
                release_id TEXT, kind TEXT, member_id TEXT, voice_version TEXT,
                survey_version TEXT, config TEXT, payload TEXT, moderation TEXT,
                PRIMARY KEY(site, id), UNIQUE(site, request_key)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS voice_entries_received ON voice_entries (site, created, id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS voice_entries_summary "
            "ON voice_entries (site, release_id, voice_version, survey_version, kind, moderation)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS voice_refinements (
                site TEXT, entry_id TEXT, status TEXT, redacted_summary TEXT,
                rating INTEGER, normalized_choices TEXT, pii_masked INTEGER, updated TEXT,
                PRIMARY KEY(site, entry_id)
            )"""
        )
        yield conn


def offered(conn, site) -> dict:
    if not live_page(conn, site):
        raise HTTPException(404, "no public page")
    cfg = get_config(conn, site)
    if not cfg or not accepting(conn, site):
        return {"open": False, "voiceVersion": None, "config": None}
    # Hide draft prompts/tags/questions for disabled kinds while keeping voiceVersion over full config.
    public_cfg = {
        "review": cfg["review"]
        if (cfg.get("review") or {}).get("enabled")
        else {"enabled": False, "prompt": "", "tags": [], "requireComment": False},
        "survey": cfg["survey"]
        if (cfg.get("survey") or {}).get("enabled")
        else {"enabled": False, "title": "", "questions": []},
        "consentPurpose": cfg["consentPurpose"],
    }
    return {"open": True, "voiceVersion": voice_version(cfg), "config": public_cfg}


def _check_text(value: str, limit: int) -> str | None:
    if len(value) > limit:
        return f"{limit}자까지 쓸 수 있어요."
    if _CONTROL_CHARS.search(value):
        return "쓸 수 없는 글자가 있어요."
    return None


def validate_submission(config: dict, body: VoiceSubmission) -> dict:
    wrong: dict[str, str] = {}
    if not body.consent:
        wrong["consent"] = "동의가 필요해요."

    if body.kind == "review":
        review_cfg = config.get("review") or {}
        if not review_cfg.get("enabled"):
            raise HTTPException(403, "review is closed")
        if body.rating is None:
            wrong["rating"] = "별점을 선택해 주세요."
        comment = (body.comment or "").strip()
        if not comment and review_cfg.get("requireComment"):
            wrong["comment"] = "후기 내용을 입력해 주세요."
        elif comment:
            err = _check_text(comment, MAX_COMMENT)
            if err:
                wrong["comment"] = err
        allowed_tags = set(review_cfg.get("tags") or [])
        cleaned_tags = []
        for tag in body.tags:
            t = tag.strip()
            if t not in allowed_tags:
                wrong["tags"] = "허용되지 않은 태그예요."
                break
            if t not in cleaned_tags:
                cleaned_tags.append(t)
        if wrong:
            raise HTTPException(422, {"fields": wrong})
        return {"rating": body.rating, "comment": comment, "tags": cleaned_tags}

    # survey
    survey_cfg = config.get("survey") or {}
    if not survey_cfg.get("enabled"):
        raise HTTPException(403, "survey is closed")
    questions = survey_cfg.get("questions") or []
    known = {q["id"] for q in questions}
    for extra in body.answers.keys() - known:
        wrong[extra] = "없는 문항이에요."
    cleaned_answers: dict[str, str | int] = {}
    for q in questions:
        qid, qtype = q["id"], q["type"]
        raw = body.answers.get(qid)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            if q.get("required", True):
                wrong[qid] = "꼭 필요한 항목이에요."
            continue
        if qtype == "rating":
            if isinstance(raw, bool) or not isinstance(raw, int) or not (1 <= raw <= 5):
                wrong[qid] = "1에서 5 사이의 점수를 선택해 주세요."
            else:
                cleaned_answers[qid] = raw
        elif qtype == "choice":
            val = raw.strip() if isinstance(raw, str) else ""
            if val not in (q.get("options") or []):
                wrong[qid] = "보기에서 골라 주세요."
            else:
                cleaned_answers[qid] = val
        else:
            if not isinstance(raw, str):
                wrong[qid] = "문자로 입력해 주세요."
                continue
            val = raw.strip()
            err = _check_text(val, MAX_TEXT if qtype == "text" else MAX_COMMENT)
            if err:
                wrong[qid] = err
            else:
                cleaned_answers[qid] = val
    if wrong:
        raise HTTPException(422, {"fields": wrong})
    return {"answers": cleaned_answers}


def _mask_pii(text: str) -> tuple[str, bool]:
    masked = False
    out = _CONTROL_CHARS.sub(" ", text)
    for pattern, token in (
        (_EMAIL_RE, "[이메일]"),
        (_URL_RE, "[링크]"),
        (_PHONE_RE, "[연락처]"),
        (_RRN_SPACED_RE, "[번호]"),
        (_CARD_SPACED_RE, "[번호]"),
        (_ACCOUNT_SPACED_RE, "[번호]"),
        (_LONG_DIGITS_RE, "[번호]"),
    ):
        updated, count = pattern.subn(token, out)
        if count:
            masked = True
            out = updated
    out = re.sub(r"\s+", " ", out).strip()
    if len(out) > MAX_SUMMARY:
        out = out[: MAX_SUMMARY - 1].rstrip() + "…"
    return out, masked


def refine(kind: str, config: dict, payload: dict) -> dict:
    """Phase-1 deterministic automatic refinement and de-identification."""
    try:
        if kind == "review":
            summary, masked = _mask_pii(payload.get("comment") or "")
            return {
                "status": "ready",
                "redactedSummary": summary,
                "rating": payload.get("rating"),
                "normalizedChoices": {"tags": list(payload.get("tags") or [])},
                "piiMasked": masked,
            }
        # survey
        questions = (config.get("survey") or {}).get("questions") or []
        answers = payload.get("answers") or {}
        normalized: dict[str, str | int] = {}
        text_parts: list[str] = []
        masked = False
        for q in questions:
            qid, qtype = q["id"], q["type"]
            if qid not in answers:
                continue
            val = answers[qid]
            if qtype in ("rating", "choice"):
                normalized[qid] = val
            else:
                part, part_masked = _mask_pii(str(val))
                masked = masked or part_masked
                if part:
                    text_parts.append(part)
        joined = " / ".join(text_parts)
        if len(joined) > MAX_SUMMARY:
            joined = joined[: MAX_SUMMARY - 1].rstrip() + "…"
        return {
            "status": "ready",
            "redactedSummary": joined,
            "rating": None,
            "normalizedChoices": normalized,
            "piiMasked": masked,
        }
    except Exception:  # noqa: BLE001 - never lose the raw entry if automatic refinement fails
        return {
            "status": "needs_review",
            "redactedSummary": "",
            "rating": None,
            "normalizedChoices": {},
            "piiMasked": False,
        }


def receive(
    conn,
    site: str,
    key: str,
    body: VoiceSubmission,
    sender: str,
    member_id: str | None = None,
) -> dict:
    digest = modules.digest_of(body)
    # Match forms.receive: one idempotency key per site, regardless of login state transitions.
    scoped_key = key
    # A retry returns the original entry even after voice is closed or config changed.
    if old := modules.earlier(conn, "voice_entries", site, scoped_key, digest):
        row = conn.execute(
            "SELECT release_id, kind FROM voice_entries WHERE site=? AND id=?",
            (site, old[0]),
        ).fetchone()
        ref = conn.execute(
            "SELECT status FROM voice_refinements WHERE site=? AND entry_id=?",
            (site, old[0]),
        ).fetchone()
        return {
            "entryId": old[0],
            "kind": row[1] if row else body.kind,
            "releaseId": row[0] if row else "",
            "receivedAt": old[1],
            "refinementStatus": ref[0] if ref else "ready",
        }
    page = live_page(conn, site)
    if not page:
        raise HTTPException(404, "no public page")
    cfg = get_config(conn, site)
    if not cfg or not accepting(conn, site):
        raise HTTPException(403, "voice is closed")
    if body.voiceVersion != voice_version(cfg):
        raise HTTPException(409, "VOICE_CHANGED")
    payload = validate_submission(cfg, body)
    now = datetime.now(UTC)
    midnight = now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    stored = conn.execute(
        "SELECT COUNT(*) FROM voice_entries WHERE site=? AND created>=?",
        (site, stamp(midnight)),
    ).fetchone()[0]
    if stored >= DAILY_ENTRIES:
        raise HTTPException(429, "Daily voice limit reached")
    modules.limit(MODULE, site, member_id or sender)

    entry_id = uuid4().hex
    created = stamp(now)
    refined = refine(body.kind, cfg, payload)
    v_ver = voice_version(cfg)
    s_ver = survey_version(cfg)
    conn.execute(
        "INSERT INTO voice_entries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            site,
            entry_id,
            scoped_key,
            digest,
            created,
            page["releaseId"],
            body.kind,
            member_id,
            v_ver,
            s_ver,
            json.dumps(cfg, ensure_ascii=False),
            json.dumps(payload, ensure_ascii=False),
            "pending",
        ),
    )
    conn.execute(
        "INSERT INTO voice_refinements VALUES (?,?,?,?,?,?,?,?)",
        (
            site,
            entry_id,
            refined["status"],
            refined["redactedSummary"],
            refined["rating"],
            json.dumps(refined["normalizedChoices"], ensure_ascii=False),
            int(refined["piiMasked"]),
            created,
        ),
    )
    modules.notify(conn, MODULE, site, entry_id, created)
    log.info(
        "VOICE_RECEIVED site=%s entry=%s kind=%s pii_masked=%s",
        site,
        entry_id,
        body.kind,
        int(refined["piiMasked"]),
    )
    return {
        "entryId": entry_id,
        "kind": body.kind,
        "releaseId": page["releaseId"],
        "receivedAt": created,
        "refinementStatus": refined["status"],
    }


def _has_tables(conn) -> bool:
    if not isinstance(conn, sqlite3.Connection):
        return True
    return bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='voice_entries'"
        ).fetchone()
    )


def listing(
    conn,
    site: str,
    *,
    kind: str | None = None,
    release_id: str | None = None,
    moderation: str | None = None,
    before: str | None = None,
    only: str | None = None,
) -> dict:
    if not _has_tables(conn):
        if before:
            raise HTTPException(404, "unknown entry")
        return {"items": [], "next": None}
    where, values = "e.site=?", [site]
    for col, val in (
        ("e.kind", kind),
        ("e.release_id", release_id),
        ("e.moderation", moderation),
        ("e.id", only),
    ):
        if val is not None:
            where += f" AND {col}=?"
            values.append(val)
    if before:
        last = conn.execute(
            "SELECT created, id FROM voice_entries WHERE site=? AND id=?", (site, before)
        ).fetchone()
        if not last:
            raise HTTPException(404, "unknown entry")
        where += " AND (e.created, e.id) < (?, ?)"
        values += list(last)
    rows = conn.execute(
        "SELECT e.id, e.created, e.release_id, e.kind, e.member_id, e.config, e.payload, e.moderation, "
        "r.status, r.redacted_summary, r.rating, r.normalized_choices, r.pii_masked "
        "FROM voice_entries e "
        "LEFT JOIN voice_refinements r ON r.site=e.site AND r.entry_id=e.id "
        f"WHERE {where} ORDER BY e.created DESC, e.id DESC LIMIT ?",
        (*values, PAGE_SIZE + 1),
    ).fetchall()
    items = []
    for (
        entry_id,
        created,
        rel_id,
        entry_kind,
        member_id,
        config_json,
        payload_json,
        mod,
        ref_status,
        redacted,
        rating,
        norm_json,
        pii_masked,
    ) in rows[:PAGE_SIZE]:
        entry_cfg = json.loads(config_json)
        entry_payload = json.loads(payload_json)
        survey_answers = None
        if entry_kind == "survey":
            raw_answers = entry_payload.get("answers") or {}
            survey_answers = [
                {
                    "id": q["id"],
                    "label": q["label"],
                    "type": q["type"],
                    "value": raw_answers[q["id"]],
                }
                for q in (entry_cfg.get("survey") or {}).get("questions") or []
                if q["id"] in raw_answers
            ]
        items.append(
            {
                "entryId": entry_id,
                "receivedAt": created,
                "releaseId": rel_id,
                "voiceVersion": voice_version(entry_cfg),
                "kind": entry_kind,
                "memberId": member_id,
                "moderation": mod,
                "payload": entry_payload,
                "surveyAnswers": survey_answers,
                "refinement": {
                    "status": ref_status or "needs_review",
                    "redactedSummary": redacted or "",
                    "rating": rating,
                    "normalizedChoices": json.loads(norm_json) if norm_json else {},
                    "piiMasked": bool(pii_masked),
                },
            }
        )
    return {"items": items, "next": items[-1]["entryId"] if len(rows) > PAGE_SIZE else None}


def moderate(conn, site: str, entry_id: str, moderation: str) -> dict:
    if not conn.execute(
        "UPDATE voice_entries SET moderation=? WHERE site=? AND id=?",
        (moderation, site, entry_id),
    ).rowcount:
        raise HTTPException(404, "unknown entry")
    return listing(conn, site, only=entry_id)["items"][0]


def summary(
    conn,
    site: str,
    *,
    release_id: str | None = None,
    voice_version_filter: str | None = None,
) -> dict:
    """B12: Return only founder-approved, de-identified aggregates for proposals.

    When voiceVersion is specified, counts and aggregates are scoped to that exact config version.
    Otherwise, reviews aggregate across the release scope while survey questionCounts are scoped to
    the current survey.questions hash (surveyVersion) so unrelated review/consent edits do not drop
    survey aggregates and renamed question IDs never merge across survey revisions.
    """
    current_cfg = get_config(conn, site)
    target_survey_version = (
        None if voice_version_filter else (survey_version(current_cfg) if current_cfg else None)
    )
    if not _has_tables(conn):
        return {
            "releaseId": release_id,
            "voiceVersion": voice_version_filter,
            "surveyVersion": target_survey_version,
            "approvedCount": 0,
            "pendingCount": 0,
            "hiddenCount": 0,
            "reviews": {
                "count": 0,
                "averageRating": None,
                "ratingDistribution": {str(i): 0 for i in range(1, 6)},
                "tagCounts": {},
                "redactedHighlights": [],
            },
            "surveys": {
                "count": 0,
                "questionCounts": {},
                "redactedHighlights": [],
            },
        }
    where, values = "site=?", [site]
    if release_id is not None:
        where += " AND release_id=?"
        values.append(release_id)
    if voice_version_filter is not None:
        where += " AND voice_version=?"
        values.append(voice_version_filter)
    counts = dict(
        conn.execute(
            f"SELECT moderation, COUNT(*) FROM voice_entries WHERE {where} GROUP BY moderation",
            values,
        ).fetchall()
    )

    row_where, row_values = "e.site=? AND e.moderation='approved' AND r.status='ready'", [site]
    if release_id is not None:
        row_where += " AND e.release_id=?"
        row_values.append(release_id)
    if voice_version_filter is not None:
        row_where += " AND e.voice_version=?"
        row_values.append(voice_version_filter)
    rows = conn.execute(
        "SELECT e.kind, e.survey_version, r.redacted_summary, r.rating, r.normalized_choices "
        "FROM voice_entries e "
        "JOIN voice_refinements r ON r.site=e.site AND r.entry_id=e.id "
        f"WHERE {row_where} ORDER BY e.created DESC, e.id DESC",
        row_values,
    ).fetchall()

    rating_dist = {str(i): 0 for i in range(1, 6)}
    tag_counts: dict[str, int] = {}
    review_highlights: list[str] = []
    review_count = 0
    rating_sum = 0

    survey_count = 0
    question_counts: dict[str, dict[str, int]] = {}
    survey_highlights: list[str] = []

    for entry_kind, entry_survey_version, redacted, rating, norm_json in rows:
        norm = json.loads(norm_json) if norm_json else {}
        if entry_kind == "review":
            review_count += 1
            if isinstance(rating, int) and 1 <= rating <= 5:
                rating_dist[str(rating)] += 1
                rating_sum += rating
            for tag in norm.get("tags") or []:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
            if redacted and len(review_highlights) < 10:
                review_highlights.append(redacted)
        else:
            if not voice_version_filter and (
                target_survey_version is None or entry_survey_version != target_survey_version
            ):
                continue
            survey_count += 1
            for qid, val in norm.items():
                bucket = question_counts.setdefault(qid, {})
                sval = str(val)
                bucket[sval] = bucket.get(sval, 0) + 1
            if redacted and len(survey_highlights) < 10:
                survey_highlights.append(redacted)

    return {
        "releaseId": release_id,
        "voiceVersion": voice_version_filter,
        "surveyVersion": target_survey_version,
        "approvedCount": counts.get("approved", 0),
        "pendingCount": counts.get("pending", 0),
        "hiddenCount": counts.get("hidden", 0),
        "reviews": {
            "count": review_count,
            "averageRating": round(rating_sum / review_count, 2) if review_count else None,
            "ratingDistribution": rating_dist,
            "tagCounts": tag_counts,
            "redactedHighlights": review_highlights,
        },
        "surveys": {
            "count": survey_count,
            "questionCounts": question_counts,
            "redactedHighlights": survey_highlights,
        },
    }
