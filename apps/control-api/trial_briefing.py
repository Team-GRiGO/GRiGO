"""Owner-scoped rehearsal with a fixed catalog and a separate, unpublished preview."""

import asyncio
import hashlib
import json
import logging
import sqlite3
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, model_validator

from packages.local import db, get, owner, put
from packages.sitespec import ROOT, Strict
from packages.trial_environment import enabled, local_only
from packages.visits import KST, collecting, live_page, visit_report, visit_store

KIND = "trial-briefing"
FLAG = "GRIGO_TRIAL_BRIEFING"
# The only inputs are locally reviewed, fictional fixtures. Never fetch a URL.
try:
    CATALOG = {
        item["id"]: item for item in json.loads((ROOT / "fixtures/trial-briefing.json").read_text("utf8"))
    }
except FileNotFoundError:
    # The local catalog is deliberately absent from release builds.
    CATALOG = {}
OPTIONS = {
    field: sorted({n[field] for n in CATALOG.values() if n[field]})
    for field in ("industry", "region", "topic")
}


def require_catalog():
    if not CATALOG:
        raise HTTPException(404)


@asynccontextmanager
async def lifespan(_):
    # One local pass before serving requests. A failed refresh must not block login.
    if enabled(FLAG) and CATALOG:
        try:
            await asyncio.to_thread(refresh_saved)
        except (OSError, sqlite3.Error) as error:
            logging.getLogger(__name__).warning("Trial briefings unavailable: %s", type(error).__name__)
    yield


router = APIRouter(
    prefix="/v1/sites/{siteId}/trial/briefing",
    dependencies=[Depends(local_only(FLAG)), Depends(require_catalog), Depends(owner)],
    lifespan=lifespan,
    include_in_schema=False,
)


class Profile(Strict):
    industry: str
    region: str
    staff: int | None = Field(None, ge=0, le=100000, strict=True)
    interests: list[str] = Field(default_factory=list, max_length=12)
    exclusions: list[str] = Field(default_factory=list, max_length=12)
    frequency: Literal["manual", "weekly", "daily"] = "manual"

    @model_validator(mode="after")
    def valid(self):
        if self.industry not in OPTIONS["industry"] or self.region not in OPTIONS["region"]:
            raise ValueError("Select a trial industry and region")
        topics = self.interests + self.exclusions
        if len(set(topics)) != len(topics) or not set(topics).issubset(OPTIONS["topic"]):
            raise ValueError("Invalid or conflicting topic preferences")
        return self


class Save(Strict):
    version: int = Field(ge=0, strict=True)
    profile: Profile


class Action(Strict):
    version: int = Field(ge=0, strict=True)
    noticeId: str
    action: Literal["preview", "later", "dismiss", "restore", "amend", "expire", "withdraw"]


class CopyDecision(Strict):
    version: int = Field(ge=1, strict=True)
    noticeId: str
    field: Literal["price", "refund", "terms"]
    action: Literal["approve", "undo"]
    before: str
    after: str
    confirmed: bool = Field(strict=True)


def now():
    return datetime.now(KST).replace(microsecond=0)


def revision(item):
    return hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()


def initial_source(item, today):
    return {
        "id": item["id"],
        "revision": revision(item),
        "issuer": item["issuer"],
        "title": item["title"],
        "url": item["url"],
        "summary": item["summary"],
        "published": (today - timedelta(days=7)).isoformat(),
        "effective": (today - timedelta(days=1)).isoformat(),
        "deadline": (today + timedelta(days=20)).isoformat(),
        "collected": today.isoformat(),
        "history": [],
    }


def matches(item, profile):
    if any(item[k] and item[k] != profile[k] for k in ("industry", "region")):
        return False
    if profile["interests"] and item["topic"] not in profile["interests"]:
        return False
    if item["topic"] in profile["exclusions"]:
        return False
    limit = item["maxStaff"]
    return limit is None or profile["staff"] is None or profile["staff"] <= limit


def status(source, day):
    if source.get("withdrawn"):
        return "withdrawn"
    return "expired" if source["deadline"] < day else "active"


def traffic(conn, site):
    if not collecting(conn, site):
        return {"state": "off"}
    report = visit_report(conn, site)
    if not report:
        return {"state": "unpublished"}
    return {
        "state": "recorded",
        "asOf": report["asOf"],
        "visitors": sum(report["dailyVisitors"]),
        "release": report["baseRelease"],
    }


def outdated(conn, site, metrics, at):
    if not collecting(conn, site):
        return metrics["state"] != "off"
    page = live_page(conn, site)
    if not page:
        return metrics["state"] != "unpublished"
    return metrics.get("release") != page["releaseId"] or metrics.get("asOf") != at.date().isoformat()


def context(metrics):
    if metrics["state"] == "off":
        return "방문 기록 수집을 꺼서 사업 조건만 참고했어요."
    if metrics["state"] == "unpublished":
        return "아직 공개 전이에요. 첫 화면을 준비할 때 검토해 보세요."
    if not metrics["visitors"]:
        return "최근 7일간 방문이 없어 효과를 판단하기 어려워요."
    return "방문 기록이 있어요. 수정 전후의 방문과 문의 변화를 함께 확인하세요."


def prepare(state, at):
    """Run only on a local refresh or a change. Never generate a proposal on login."""
    cards, profile = {}, state["profile"]
    for key, source in state["sources"].items():
        item = CATALOG[key]
        if not matches(item, profile) or status(source, at.date().isoformat()) != "active":
            continue
        old = state["cards"].get(key, {})
        missing = item["maxStaff"] is not None and profile["staff"] is None
        cards[key] = {
            "id": key,
            "topic": item["topic"],
            "choice": state["choices"].get(key, "show"),
            "question": "현재 직원은 몇 명인가요?" if missing else None,
            "impact": item["impact"],
            "next": item["next"],
            "preview": old.get("preview"),
        }
        if old.get("preview") and "trialCopy" in old:
            cards[key].update(review=old["review"], trialCopy=old["trialCopy"])
    state.update(cards=cards, savedAt=at.isoformat(), context=context(state["metrics"]))


def view(conn, site, state, at):
    if not state:
        return {"version": 0, "options": OPTIONS, "profile": None, "cards": [], "sources": []}
    stale = outdated(conn, site, state["metrics"], at) or catalog_changed(state)
    day = at.date().isoformat()
    cards, sources = [], []
    for key, source in state["sources"].items():
        if key not in CATALOG:
            continue
        reason = status(source, day)
        sources.append({**source, "status": reason})
        if not stale and reason == "active" and key in state["cards"]:
            cards.append(state["cards"][key])
    return {
        "version": state["version"],
        "options": OPTIONS,
        "profile": state["profile"],
        "savedAt": state["savedAt"],
        "stale": stale,
        "metrics": None if stale else state["metrics"],
        "context": None if stale else state["context"],
        "cards": cards,
        "sources": sources,
    }


def read(conn, site, expected):
    state = get(conn, site, KIND, "current")
    if (state["version"] if state else 0) != expected:
        raise HTTPException(409, "BRIEFING_CHANGED")
    return state


def catalog_changed(state):
    sources = state["sources"]
    return sources.keys() != CATALOG.keys() or any(
        sources[key].get("revision") != revision(item) for key, item in CATALOG.items()
    )


def refresh(state, profile, metrics, at):
    # Keep source dates, withdrawals and choices across restarts. A revised local
    # fixture invalidates its previous suggestion, never extending its deadline.
    previous = state.get("profile")
    if (not previous or {**previous, "frequency": profile["frequency"]} != profile
            or any(state["metrics"].get(k) != metrics.get(k) for k in ("state", "release"))):
        state["cards"] = {}
    sources = {}
    for key, item in CATALOG.items():
        old = state["sources"].get(key)
        if old and old.get("revision") == revision(item):
            sources[key] = old
            continue
        state["cards"].pop(key, None)
        source = initial_source(item, at.date())
        if old:
            for field in ("published", "effective", "deadline", "history", "withdrawn"):
                if field in old:
                    source[field] = old[field]
        sources[key] = source
    state.update(profile=profile, metrics=metrics, sources=sources)
    prepare(state, at)


def refresh_saved():
    """Refresh existing trial owners only. No account lookup, provider or remote search."""
    if not enabled(FLAG) or not CATALOG:
        raise ValueError("Local trial briefing must be enabled with a fixture catalog")
    with db(read_only=True) as conn:
        sites = conn.execute("SELECT site FROM records WHERE kind=? AND id='current'", (KIND,)).fetchall()
    updated = failed = 0
    for site, in sites:
        try:
            # Re-read under the per-update writer lock so a newer profile wins.
            with visit_store() as conn:
                state = get(conn, site, KIND, "current")
                if not state:
                    continue
                at = now()
                refresh(state, state["profile"], traffic(conn, site), at)
                store(conn, site, state, at)
            updated += 1
        except (AttributeError, KeyError, TypeError, ValueError, sqlite3.Error) as error:
            failed += 1
            logging.getLogger(__name__).warning("Trial briefing skipped: %s", type(error).__name__)
    return updated, failed


def store(conn, site, state, at):
    state["version"] += 1
    put(conn, site, KIND, "current", state)
    return view(conn, site, state, at)


@router.get("")
def briefing(siteId: str):
    with db(read_only=True) as conn:
        return view(conn, siteId, get(conn, siteId, KIND, "current"), now())


@router.post("/profile")
def save(siteId: str, body: Save):
    with visit_store() as conn:
        state = read(conn, siteId, body.version)
        at = now()
        if not state:
            state = {"version": 0, "choices": {}, "sources": {}}
        refresh(state, body.profile.model_dump(), traffic(conn, siteId), at)
        return store(conn, siteId, state, at)


@router.post("/actions")
def act(siteId: str, body: Action):
    with db() as conn:
        state = read(conn, siteId, body.version)
        key, action, at = body.noticeId, body.action, now()
        if not state or key not in state["sources"]:
            raise HTTPException(404)
        if catalog_changed(state):
            raise HTTPException(409, "BRIEFING_CHANGED")
        source = state["sources"][key]
        today = at.date()
        if status(source, today.isoformat()) != "active":
            raise HTTPException(409, "NOTICE_UNAVAILABLE")
        if action in ("amend", "expire", "withdraw"):
            # Trial controls can only change these fixtures for the current site.
            previous = source["deadline"]
            if action == "amend":
                if source["history"]:
                    raise HTTPException(409, "ALREADY_AMENDED")
                source["deadline"] = (date.fromisoformat(previous) + timedelta(days=7)).isoformat()
            elif action == "expire":
                source["deadline"] = (today - timedelta(days=1)).isoformat()
            else:
                source["withdrawn"] = True
            source["history"].append({
                "at": at.isoformat(), "action": action, "before": previous, "after": source["deadline"],
            })
            state["cards"].pop(key, None)
            prepare(state, at)
        else:
            card = state["cards"].get(key)
            if not card or outdated(conn, siteId, state["metrics"], at):
                raise HTTPException(409, "BRIEFING_CHANGED")
            if action == "preview":
                if card["question"] or card["choice"] != "show":
                    raise HTTPException(409, "CONFIRM_CONDITIONS")
                # No paths to draft/current, proposal, pricing, or publication records.
                card["preview"] = CATALOG[key]["copy"]
                if "trialCopy" not in card and (review := CATALOG[key].get("review")):
                    card["review"] = review
                    card["trialCopy"] = {field: change["before"] for field, change in review.items()}
            else:
                card["choice"] = "show" if action == "restore" else action
                state["choices"][key] = card["choice"]
                card["preview"] = None
                card.pop("trialCopy", None)
                card.pop("review", None)
        return store(conn, siteId, state, at)


@router.post("/copy")
def decide(siteId: str, body: CopyDecision):
    """Compare and swap one reviewed text in the private trial record only."""
    with db() as conn:
        state = read(conn, siteId, body.version)
        key, field, at = body.noticeId, body.field, now()
        if (not state or catalog_changed(state) or outdated(conn, siteId, state["metrics"], at)
                or key not in state["cards"] or status(state["sources"][key], at.date().isoformat()) != "active"):
            raise HTTPException(409, "BRIEFING_CHANGED")
        card = state["cards"][key]
        if not body.confirmed or not card["preview"] or card["question"] or card["choice"] != "show":
            raise HTTPException(409, "CONFIRM_REVIEW")
        pair = CATALOG[key].get("review", {}).get(field)
        if not pair or pair != card.get("review", {}).get(field) or pair != {"before": body.before, "after": body.after}:
            raise HTTPException(409, "BRIEFING_CHANGED")
        previous, target = ("before", "after") if body.action == "approve" else ("after", "before")
        if card.get("trialCopy", {}).get(field) != pair[previous]:
            raise HTTPException(409, "BRIEFING_CHANGED")
        card["trialCopy"][field] = pair[target]
        return store(conn, siteId, state, at)
