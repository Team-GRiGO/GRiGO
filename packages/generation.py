"""Generation-only notices; never part of the page published to visitors."""
from typing import Annotated

from pydantic import AfterValidator, Field, TypeAdapter, ValidationError

from packages.sitespec import ID, Strict, plain


class Note(Strict):
    id: ID
    title: plain(120)
    detail: plain(500)
    required: bool = Field(strict=True)


def unique(notes: list[Note]) -> list[Note]:
    if len({note.id for note in notes}) != len(notes):
        raise ValueError("duplicate note ids")
    return notes


Notes = Annotated[list[Note], Field(max_length=5), AfterValidator(unique)]
NOTES = TypeAdapter(Notes)


def checked(value) -> list[Note]:
    try:
        return NOTES.validate_python(value)
    except ValidationError:
        return []  # Optional notices must not discard an otherwise valid page.


RULES = """
생성 후 확인할 점은 최상위 notes 배열에 선택적으로 최대 5개까지 쓴다.
notes는 위 출력 예시의 필드 제한에 허용하는 추가 필드다.
빠진 정보를 언급하지 말라는 규칙은 공개 페이지 문구에만 적용하며 notes에는 적용하지 않는다.
각 항목은 id(영문자로 시작하는 식별자), title(120자 이하), detail(500자 이하), required(불리언)다.
title과 detail은 한국어 일반 글자로 쓰고 HTML과 제어 문자는 넣지 않는다.
중요한 안내 한두 개만 우선하고 detail은 가능하면 120자 이내 한 문장으로 짧게 쓴다.
실제로 예시로 채운 내용이나 교체가 필요한 사진처럼 생성 결과에서 확인할 수 있는 내용만 쓴다.
불확실한 내용을 사실로 단정하지 않는다. 확인할 점이 없으면 생략하거나 빈 배열로 쓴다.
공개 전에 꼭 확인해야 하면 required를 true로 쓴다. 필수라는 뜻이지 공개를 자동 차단하는 기능은 아니다.
템플릿·모델·파일 이름이나 처리 시간 같은 개발용 정보는 넣지 않는다. 질문과 사진 업로드 요구는 여기에 쓰지 않는다.
"""
