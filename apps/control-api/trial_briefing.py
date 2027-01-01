"""Owner-scoped rehearsal with a fixed catalog and a separate, unpublished preview."""

import json
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, model_validator

from packages.local import db, get, owner, put
from packages.sitespec import ROOT, Strict
from packages.trial_environment import local_only
from packages.visits import KST, collecting, live_page, visit_report, visit_store

KIND = "trial-briefing"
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


router = APIRouter(
    prefix="/v1/sites/{siteId}/trial/briefing",
    dependencies=[Depends(local_only("GRIGO_TRIAL_BRIEFING")), Depends(require_catalog), Depends(owner)],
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


def now():
    return datetime.now(KST).replace(microsecond=0)


def initial_source(item, today):
    return {
        "id": item["id"],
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
    """Prepare the cards on explicit refresh only. A login reads the stored result."""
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
    state.update(cards=cards, savedAt=at.isoformat(), context=context(state["metrics"]))


def view(conn, site, state, at):
    if not state:
        return {"version": 0, "options": OPTIONS, "profile": None, "cards": [], "sources": []}
    stale = outdated(conn, site, state["metrics"], at)
    day = at.date().isoformat()
    cards, sources = [], []
    for key, source in state["sources"].items():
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


def store(conn, site, state, at):
    state["version"] += 1
    put(conn, site, KIND, "current", state)
    return view(conn, site, state, at)


@router.get("")
def briefing(siteId: str):
    with db() as conn:
        return view(conn, siteId, get(conn, siteId, KIND, "current"), now())


@router.post("/profile")
def save(siteId: str, body: Save):
    with visit_store() as conn:
        state = read(conn, siteId, body.version)
        at = now()
        if not state:
            state = {
                "version": 0,
                "choices": {},
                "sources": {k: initial_source(v, at.date()) for k, v in CATALOG.items()},
            }
        profile, metrics = body.profile.model_dump(), traffic(conn, siteId)
        # Notification frequency isn't a qualification or part of the preview.
        previous = state.get("profile")
        if not previous or {**previous, "frequency": profile["frequency"]} != profile:
            state["cards"] = {}
        # These suggestions use catalog copy, not the changing visitor count.
        # Keep their provenance tied to the release and collection permission.
        elif any(state["metrics"].get(k) != metrics.get(k) for k in ("state", "release")):
            for card in state["cards"].values():
                card["preview"] = None
        state.update(profile=profile, metrics=metrics)
        prepare(state, at)
        return store(conn, siteId, state, at)


@router.post("/actions")
def act(siteId: str, body: Action):
    with db() as conn:
        state = read(conn, siteId, body.version)
        key, action, at = body.noticeId, body.action, now()
        if not state or key not in state["sources"]:
            raise HTTPException(404)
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
            else:
                card["choice"] = "show" if action == "restore" else action
                state["choices"][key] = card["choice"]
                card["preview"] = None
        return store(conn, siteId, state, at)
