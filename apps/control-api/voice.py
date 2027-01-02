import os
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from jobs import Caller, asking
from pydantic import Field

from packages import voice
from packages.local import db, owner
from packages.sitespec import B, Page, Strict
from packages.visits import split

router = APIRouter(prefix="/v1/sites/{siteId}", dependencies=[Depends(owner)])
SPLIT = {501: {"description": "Voice unavailable in split DB test mode"}}


class VoiceSwitch(Strict):
    open: bool


class VoiceSettings(Strict):
    open: bool
    voiceVersion: str | None
    config: voice.VoiceConfig | None


class VoiceRequest(Strict):
    request: str = Field(min_length=1, max_length=2000)
    spec: Page
    # The setup on the screen, saved or not.
    config: voice.VoiceConfig | None = None


class VoiceProposal(Strict):
    config: voice.VoiceConfig | None = None
    # What surveys and reviews cannot do, in the model's words.
    reason: str | None = None


class VoiceRefinement(Strict):
    status: Literal["ready", "needs_review", "failed"]
    redactedSummary: str
    rating: int | None
    normalizedChoices: dict[str, Any]
    piiMasked: bool


class SurveyAnswerDetail(Strict):
    id: str
    label: str
    type: Literal["rating", "choice", "text", "long"]
    value: str | int


class VoiceEntry(Strict):
    entryId: str
    receivedAt: datetime
    releaseId: str
    voiceVersion: str
    kind: Literal["review", "survey"]
    memberId: str | None
    moderation: Literal["pending", "approved", "hidden"]
    payload: dict[str, Any]
    surveyAnswers: list[SurveyAnswerDetail] | None = None
    refinement: VoiceRefinement


class VoiceEntryList(Strict):
    items: list[VoiceEntry]
    next: str | None


class VoiceModerationUpdate(Strict):
    moderation: Literal["pending", "approved", "hidden"]


class ReviewAggregate(Strict):
    count: int
    averageRating: float | None
    ratingDistribution: dict[str, int]
    tagCounts: dict[str, int]


class SurveyAggregate(Strict):
    count: int
    questionCounts: dict[str, dict[str, int]]


class VoiceSummary(Strict):
    releaseId: str | None
    voiceVersion: str | None
    surveyVersion: str | None
    approvedCount: int
    pendingCount: int
    hiddenCount: int
    reviews: ReviewAggregate
    surveys: SurveyAggregate


def _require_not_split():
    if split():
        raise HTTPException(501, "Voice is unavailable in split DB test mode")


@router.get("/voice", response_model=VoiceSettings, responses=SPLIT)
def voice_settings(siteId: str):
    _require_not_split()
    with db(read_only=True) as conn:
        return voice.settings(conn, siteId)


@router.post("/voice", response_model=VoiceSettings, responses=SPLIT)
def save_voice_settings(siteId: str, body: voice.VoiceConfig):
    """Create or update survey/review configuration for this site."""
    _require_not_split()
    with db() as conn:
        return voice.save_config(conn, siteId, body)


@router.post(
    "/voice/open",
    response_model=VoiceSwitch,
    responses={
        409: {"description": "VOICE_NOT_CONFIGURED: save voice settings before opening"},
        503: {"description": "This server may not take voice submissions yet"},
        **SPLIT,
    },
)
def update_voice_open(siteId: str, body: VoiceSwitch):
    _require_not_split()
    if body.open and not voice.enabled():
        raise HTTPException(503, "Voice is not ready on this server")
    with db() as conn:
        voice.set_open(conn, siteId, body.open)
    return body


@router.post(
    "/voice/proposal",
    response_model=VoiceProposal,
    response_model_exclude_none=True,
    responses={
        429: {"description": "Too many requests now or today"},
        502: {"description": "The AI gave no usable setup"},
        **SPLIT,
    },
)
def propose_voice(siteId: str, body: VoiceRequest, caller: Caller):
    """A survey and review setup written by the AI for the founder to check. Nothing is stored or published."""
    _require_not_split()
    if siteId == B["siteId"]:
        raise HTTPException(403)
    if os.getenv("GRIGO_ROLE") == "be1":
        raise HTTPException(502, "The AI is off on this server")
    from workers.ai.provider import usage_task
    from workers.ai.voice import write_voice

    try:
        # Shares the daily limit of form proposals.
        with asking(siteId, "-forms", caller), usage_task(site_id=siteId):
            now = body.config and body.config.model_dump(exclude_none=True)
            return write_voice(body.request, body.spec.model_dump(exclude_none=True), now)
    except HTTPException:
        raise
    except Exception:
        # The provider already logged why, without the request.
        raise HTTPException(502, "The proposal is unavailable") from None


@router.get(
    "/voice/entries",
    response_model=VoiceEntryList,
    responses={404: {"description": "Unknown before"}, **SPLIT},
)
def voice_entries(
    siteId: str,
    kind: Literal["review", "survey"] | None = None,
    releaseId: str | None = None,
    moderation: Literal["pending", "approved", "hidden"] | None = None,
    before: str | None = None,
):
    _require_not_split()
    with db(read_only=True) as conn:
        return voice.listing(
            conn,
            siteId,
            kind=kind,
            release_id=releaseId,
            moderation=moderation,
            before=before,
        )


@router.post(
    "/voice/entries/{entryId}",
    response_model=VoiceEntry,
    responses={404: {"description": "Unknown entry"}, **SPLIT},
)
def moderate_voice_entry(siteId: str, entryId: str, body: VoiceModerationUpdate):
    """Approve, hide, or return a visitor entry to pending."""
    _require_not_split()
    with voice.voice_store() as conn:
        return voice.moderate(conn, siteId, entryId, body.moderation)


@router.get("/voice/summary", response_model=VoiceSummary, responses=SPLIT)
def voice_summary(siteId: str, releaseId: str | None = None, voiceVersion: str | None = None):
    """Approved, de-identified aggregates for proposals (B12)."""
    _require_not_split()
    with db(read_only=True) as conn:
        return voice.summary(
            conn,
            siteId,
            release_id=releaseId,
            voice_version_filter=voiceVersion,
        )
