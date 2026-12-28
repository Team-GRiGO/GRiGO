"""Pick what to ask back after a page is made. No model or network is used."""

import re

MAX_QUESTIONS = 3
# A request this long, or one listing this many things, already says what is offered.
LONG, LISTED = 80, 3

# Mentioning a topic counts as told, even "후기는 넣지 마": asking again is worse
# than not asking.
# shortcut: word patterns miss unusual wording. Let the model report what is missing
# in its generation reply when that can be tested.
TOLD = {
    "schedule": r"[월화수목금토일]요일|평일|주말|매일|매주|매월|매달|격주|상시|연중"
    r"|오전|오후|아침|저녁|새벽|[월화수목금토일]{2}\s?(?:반|\d)"
    r"|주\s?\d\s?[회번]|\d\s?월(?![가-힣])|\d\s?일(?![가-힣])|\d/\d|\d:\d\d"
    r"|(?:\d|[한두세네섯곱덟홉열])\s?시(?=에|부터|까지|\s|반|$)"
    r"|일정|날짜|시간표|시간[은이을도]|(?:영업|운영|진행)\s?시간|이번\s?[주달]|다음\s?[주달]"
    r"|휴무|쉬어요|쉽니다|문\s?(?:열|여)",
    "place": r"온라인|비대면|화상|줌으로|방문|출장|택배|배달|전국|장소|주소|위치"
    r"|(?<!중)(?<!앱)(?<!화면)(?<!페이지)(?<!사이트)에서"
    r"|서울|부산|대구|인천|광주|대전|울산|세종|경기도|강원|충북|충남|충청"
    r"|전북|전남|전라|경북|경남|경상|제주"
    r"|(?<![가-힣])[가-힣]{2,3}(?<![운활자행감이노])동(?=\s|에)"
    r"|(?<![가-힣])(?:[가-힣]{2,3}(?<!문)구|[동서]대문구|[가-힣]{2,4}(?<![번지영구])역)(?=\s|에)"
    r"|[가-힣]{2}에\s?있|[가-힣]{2}\s?(?:앞|근처|옆)(?=\s|에)"
    r"|강의실|도서관|회관|강당|구청|시청|\d\s?층|출구",
    "price": r"무료|공짜|가격|금액|비용|요금|얼마|(?:수강|참가|이용|입장|관람|대여)[료비]"
    r"|회비|\d\s?[만천백]?\s?원(?!데이|룸|피스)|\d\s?만(?=에|부터)"
    r"|(?<![가-힣])[일이삼사오육칠팔구십백천만]*[십백천만]\s?원(?!데이|룸|피스|하|해)",
    "reviews": r"후기|리뷰|별점|평점",
}
OTHERS = "|".join(TOLD.values())

QUESTIONS = [
    (
        "content",
        "내용",
        "무엇을 제공하나요? 꼭 알리고 싶은 내용을 알려 주세요.",
        "핸드드립 커피, 수제 디저트, 원두 판매",
    ),
    (
        "schedule",
        "일정",
        "언제 이용할 수 있나요? 날짜나 요일, 시간을 알려 주세요. "
        "아직 안 정했으면 건너뛰어도 돼요.",
        "매주 토요일 오전 10시",
    ),
    (
        "place",
        "장소",
        "어디에서 이용할 수 있나요? 온라인이면 온라인이라고 적어 주세요. "
        "아직 안 정했으면 건너뛰어도 돼요.",
        "성수동 2층 작업실",
    ),
    (
        "price",
        "가격",
        "가격은 얼마인가요? 포함된 것도 알려 주세요. "
        "아직 안 정했으면 건너뛰어도 돼요.",
        "50,000원, 재료비 포함",
    ),
    (
        "reviews",
        "후기",
        "실제로 받은 후기가 있나요? 받은 그대로 붙여 주세요.",
        "이지은: 처음인데도 쉽게 따라 했어요",
    ),
]


def questions(prompt: str) -> list[dict]:
    """Return up to three questions about what the first request left out."""
    return [
        dict(id=id, label=label, text=text, example=example, type="text")
        for id, label, text, example in QUESTIONS
        if not told(id, prompt)
    ][:MAX_QUESTIONS]


def told(topic: str, prompt: str) -> bool:
    if topic != "content":
        return bool(re.search(TOLD[topic], prompt))
    if len(prompt.strip()) >= LONG:
        return True
    # 29,000 and 12/20 are one thing each. A day, place or price alone is not an offer.
    return any(
        sum(
            bool(re.search("[가-힣A-Za-z]{2}", re.sub(OTHERS, "", item)))
            for item in re.split(r",(?!\d{3})|/(?!\d)|[·\n]", sentence)
        )
        >= LISTED
        for sentence in re.split(r"[.!?]", prompt)
    )
