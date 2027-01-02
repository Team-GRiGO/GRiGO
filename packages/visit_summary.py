"""Extractive brief. The model can prioritize facts but cannot invent metrics."""
import json
import os
from datetime import datetime

from packages.local import blocked, db, get, put
from packages.visits import KST


def click_line(label, seen, clicked):
    if not seen:
        return f"{label}이 보인 기록이 없어 클릭률은 아직 계산할 수 없어요."
    return f"{label}이 보인 {seen}회 중 {clicked}회 눌러 클릭률은 {100 * clicked / seen:.1f}%예요."


def choices(report):
    path = report["journey"]
    prev, today = report["dailyVisitors"][-2:]
    visits = path["visits"]
    opening = [f"오늘 사이트 전체에 {today}명이 방문했고 지금 공개된 화면은 {visits}회 열렸어요."]
    if prev:
        delta = today - prev
        change = f"{abs(delta)}명 " + ("늘었어요" if delta > 0 else "줄었어요")
        opening.insert(0, f"오늘 사이트 방문자는 {today}명으로 어제와 같아요." if not delta else
                       f"오늘 사이트 방문자는 {today}명으로 어제보다 {change}.")
    actions = {s["action"] for s in path["steps"] if s["action"] != "read"}
    target = next((s for s in path["steps"] if s["id"] == path["move"] and s["action"] == "click"), None)
    behavior = [f"지금 화면을 연 {visits}회 중 {path['engaged']}회는 한 구간이 5초 이상 화면에 나타났어요."]
    if target:
        behavior = [click_line("추천 대상 버튼", target["seen"], target["clicked"])]
        advice = [f"지금 화면을 연 {visits}회 중 {visits-target['seen']}회는 이 버튼이 보이지 않아 위치를 위로 옮겨 볼 만해요."]
    elif actions:
        label = "버튼" if actions == {"click"} else "외부 링크 영역" if actions == {"outbound"} else "버튼 또는 외부 링크 영역"
        if path.get("sectionBased"):
            label = "버튼이나 링크가 있는 구간"
        behavior.insert(0, click_line(label, path["exposed"], path["clicked"]))
        advice = ["구간별로 어디까지 봤는지 확인해 보세요."]
        if path["exposed"]:
            advice.append("클릭만으로 신청이나 구매를 마쳤는지는 알 수 없어요.")
    else:
        advice = ["읽는 페이지라서 각 구간이 얼마나 자주 보였는지 살펴보세요."]
    if visits < 30:
        advice = ["아직 방문이 30회 미만이라 기록을 더 모은 뒤 판단해 보세요."]
    return [opening, behavior, advice]


def summarize(site, report, caller=None):
    if report["journey"].get("limited"):
        return dict(mode="basic", lines=[
            "오늘 모을 수 있는 방문 기록 수를 채웠어요.",
            "이후 방문과 클릭은 집계에서 빠질 수 있어요.",
            "오늘은 이 기록으로 버튼 위치 변경을 추천하지 않아요.",
        ])
    options = choices(report)
    fallback = dict(mode="basic", lines=[group[0] for group in options])
    setting = os.getenv("GRIGO_AI_SUMMARY")
    if setting == "sample" and os.getenv("GRIGO_AI_MODE") == "mock":
        return {**fallback, "mode": "sample"}
    if setting != "1" or os.getenv("GRIGO_ROLE") == "be1":
        return fallback
    try:
        from packages.credits import can_assist
        from workers.ai.provider import LIVE, ask, read

        if os.getenv("GRIGO_AI_MODE") not in LIVE:
            return fallback
        # Reuse only the same release and facts. Reserve before releasing the DB lock.
        hour = datetime.now(KST).isoformat(timespec="hours")
        slot = dict(hour=hour, release=report["baseRelease"], options=options)
        with db() as c:
            if blocked(c, site, "ai") or not can_assist(c, site, caller, "recommend"):
                return fallback
            old = get(c, site, "visit-summary", "latest") or {}
            if old.get("hour") == hour:
                if old.get("release") == slot["release"] and old.get("options") == options and old.get("lines"):
                    return dict(mode="ai", lines=old["lines"])
                return fallback
            put(c, site, "visit-summary", "latest", slot)

        def check(raw):
            lines = read(raw)["lines"]
            if not isinstance(lines, list) or len(lines) != 3 or any(
                line not in group for line, group in zip(lines, options)
            ):
                raise ValueError("select one exact sentence per group")
            return dict(mode="ai", lines=lines)

        result = ask(
            '처음 분석을 보는 운영자에게 중요한 변화, 행동, 다음 단계 순으로 요약하세요. '
            '각 배열에서 근거가 구체적인 문장을 하나씩 그대로 골라 {"lines":["...","...","..."]} JSON만 반환하세요.',
            json.dumps(options, ensure_ascii=False), check, lambda: False, "visit-summary", tokens=400, seconds=4,
        )
        with db() as c:
            put(c, site, "visit-summary", "latest", {**slot, "lines": result["lines"]})
        return result
    except Exception:
        # Provider failures must not prevent access to the report.
        return fallback
