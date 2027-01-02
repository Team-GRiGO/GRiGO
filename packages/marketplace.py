"""Team-authored catalog and account-scoped, append-only promotional credit ledger."""

import json
import os
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException

from packages import booking, customers, forms
from packages.local import get, put
from packages.sitespec import Landing, Strict

# The features a template may require, each with what must be on before it.
# Any other id is unsupported. Payments join when a real connection exists.
MODULES = {
    "customers": (customers, ()),
    "forms": (forms, ()),
    "booking": (booking, ("customers",)),
}


class ModuleState(Strict):
    id: str
    # setup: the founder can finish it with what missing lists.
    # unsupported: not registered, or this server may not run it. Nothing the founder can do.
    state: Literal["ready", "setup", "unsupported"]
    missing: list[Literal["form", "open"]]


def module_states(ids, spec, conn=None, site=None):
    """Each required module, prerequisites first. Without a site: as a new copy would start."""
    states = []
    for name in dict.fromkeys(
        name for key in ids for name in (*MODULES.get(key, (None, ()))[1], key)
    ):
        module, before = MODULES.get(name, (None, ()))
        if module is None or not all(m.enabled() for m in (module, *(MODULES[b][0] for b in before))):
            states.append({"id": name, "state": "unsupported", "missing": []})
            continue
        missing = ["form"] if name == "forms" and not (spec or {}).get("form") else []
        if site is None or not module.accepting(conn, site):
            missing.append("open")
        states.append(
            {"id": name, "state": "setup" if missing else "ready", "missing": missing}
        )
    return states


def required_modules(c, site, job):
    """What the template of this draft needs. AI edits keep it; a newly generated page does not."""
    source = get(c, site, "market-template-job", job) or get(c, site, "job-meta", job)
    return (source or {}).get("modules", [])


def template(name, heading, text):
    return Landing.model_validate(
        {
            "schemaVersion": 1,
            "pageType": "landing",
            "siteName": name,
            "blocks": [
                {"id": "hero", "type": "heading", "text": heading},
                {"id": "intro", "type": "text", "text": text},
                {
                    "id": "contact",
                    "type": "card",
                    "text": "서비스 소개와 문의 방법을 알려주세요.",
                },
            ],
        }
    ).model_dump(exclude_none=True)


CATALOG = {
    "portfolio": {
        "version": 1,
        "kind": "template",
        "title": "포트폴리오",
        "description": "작업과 서비스를 소개하는 웹사이트",
        "price": 0,
        "spec": template(
            "포트폴리오", "작업을 소개합니다", "프로젝트와 경험을 한곳에서 보여주세요."
        ),
    },
    "business": {
        "version": 1,
        "kind": "template",
        "title": "비즈니스 소개",
        "description": "서비스와 고객 문의를 안내하는 웹사이트",
        "price": 1,
        "spec": template(
            "비즈니스 소개",
            "안녕하세요, 우리 서비스를 소개합니다",
            "제공하는 서비스와 장점을 소개해 주세요.",
        ),
    },
    "class-booking": {
        "version": 1,
        "kind": "template",
        "title": "수업 예약",
        "description": "수업을 소개하고 시간별로 예약받는 웹사이트",
        "price": 0,
        "modules": ["booking"],
        "spec": template(
            "수업 예약",
            "원하는 시간에 수업을 예약하세요",
            "수업 내용과 준비물을 소개해 주세요. 방문자는 로그인한 뒤 남은 자리를 보고 예약해요.",
        ),
    },
    "launch-guide": {
        "version": 1,
        "kind": "article",
        "title": "첫 웹사이트 공개 체크리스트",
        "description": "공개하기 전에 확인할 내용",
        "price": 0,
        "content": "사이트 이름과 연락처를 확인하세요. 모바일 미리보기에서 글자가 잘 보이는지 확인하고, 공개 전에 모든 버튼의 동작을 시험하세요.",
    },
    "landing-prompt": {
        "version": 1,
        "kind": "prompt",
        "title": "서비스 소개 페이지 만들기",
        "description": "서비스와 고객을 설명하는 제작 요청",
        "price": 1,
        "content": "{서비스 이름}의 소개 사이트를 만들어 주세요. 주요 고객은 {주요 고객}입니다. 서비스의 장점과 이용 방법을 소개해 주세요.",
    },
}


def _team_item(item_id, entry):
    return dict(
        id=item_id,
        author="GRiGO 팀",
        source="GRiGO 팀",
        license="GRiGO 사이트에서 사용 및 수정 가능",
        **{"modules": [], **entry},
    )


def item(item_id, conn=None):
    entry = CATALOG.get(item_id)
    if entry is not None:
        return _team_item(item_id, entry)
    if conn is not None:
        from packages import creator

        return creator.published_item(conn, item_id)
    raise HTTPException(404, "MARKET_ITEM_UNAVAILABLE")


def catalog_items(conn, *, limit: int = 50, offset: int = 0):
    team_keys = list(CATALOG.keys())
    page_team = team_keys[offset : offset + limit]
    items = [_team_item(key, CATALOG[key]) for key in page_team]
    remaining = limit - len(items)
    if remaining > 0:
        from packages import creator

        ext_offset = max(0, offset - len(team_keys))
        items.extend(creator.published_items(conn, limit=remaining, offset=ext_offset))
    return items


def catalog_ids(conn):
    from packages import creator

    return [*CATALOG.keys(), *creator.published_ids(conn)]


def records(c, user, kind):
    return [
        json.loads(row[0])
        for row in c.execute(
            "SELECT data FROM records WHERE site=? AND kind=? ORDER BY id", (user, kind)
        )
    ]


def entry(c, user, key, amount, reason):
    old = get(c, user, "market-credit", key)
    if old is None:
        put(
            c,
            user,
            "market-credit",
            key,
            {
                "id": key,
                "amount": amount,
                "reason": reason,
                "at": datetime.now(UTC).isoformat(),
            },
        )


def grant(c, user):
    # Trial grant and AI price are deployment settings until #08 fixes pricing.
    entry(
        c,
        user,
        "initial",
        max(0, int(os.getenv("GRIGO_MARKET_TRIAL_CREDITS", "5"))),
        "체험 지급",
    )


def balance(c, user):
    return sum(row["amount"] for row in records(c, user, "market-credit"))


def debit(c, user, key, amount, reason):
    if get(c, user, "market-credit", key) is not None:
        return
    grant(c, user)
    if balance(c, user) < amount:
        raise HTTPException(409, "INSUFFICIENT_CREDITS")
    entry(c, user, key, -amount, reason)


def reserve_ai(c, caller, site, job):
    if get(c, site, "market-ai-reservation", job) is not None:
        return
    price = int(os.getenv("GRIGO_AI_CREDIT_PRICE", "0"))
    if caller is not None and price > 0:
        debit(c, caller.userId, "ai:" + job, price, "AI 작업 예약")
        put(
            c,
            site,
            "market-ai-reservation",
            job,
            {"user": caller.userId, "price": price},
        )


def settle_ai(c, site, job, status):
    reservation = get(c, site, "market-ai-reservation", job)
    if reservation and status in ("failed", "succeeded"):
        user = reservation["user"]
        entry(
            c,
            user,
            "ai-result:" + job,
            reservation["price"] if status == "failed" else 0,
            "AI 작업 반환" if status == "failed" else "AI 작업 확정",
        )
