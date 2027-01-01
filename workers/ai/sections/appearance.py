"""Keep explicit design choices on copy edits without assigning a photo by position."""

import re

from packages.sitespec import IMAGE_KEYS


WORDING = (
    r"제목|타이틀|부제|문구|문장|카피|텍스트|말투|맞춤법|오탈자|오타|설명|"
    r"\b(?:title|headline|copy|wording|text|typos?|spelling|description)\b"
)
KEEP_WORDING = re.compile(
    rf"(?:{WORDING})\s*(?:은|는|을|를|만|도)?\s*(?:그대로|유지|건드리지|바꾸지|손대지|변경하지|수정하지|놔두)|"
    rf"\b(?:keep|preserve|leave)\s+(?:the\s+)?(?:{WORDING})",
    re.IGNORECASE,
)


def copy_only(request):
    """Ambiguous requests are left to the model and the normal section checks."""
    # Quoted replacement text can itself mention a colour or a photo.
    text = re.sub(r"""["'“‘][^"'”’\n]+["'”’]""", "", request)
    if not re.search(WORDING, text, re.IGNORECASE) or KEEP_WORDING.search(text):
        return False
    # Mixed requests (e.g. title and background) must keep their visual edits.
    return not re.search(
        r"사진|이미지|그림|배경|포토|색|컬러|밝|어둡|어둬|명도|채도|대비|톤|느낌|분위기|디자인|스타일|테마|진하|진한|연하|연한|화사|선명|옅게|"
        r"파랗|파란|파랑|빨갛|빨간|빨강|초록|노랗|노란|노랑|보라|분홍|핑크|주황|검정|검은|검게|"
        r"하양|하얗|하얀|흰색|남색|회색|민트|베이지|네이비|#[0-9a-f]{6}|순서|삭제|제거|추가|삽입|옮겨|바꾸고|그리고|"
        r"오렌지|골드|연두|카키|황금|은빛|금빛|실버|올리브|버건디|코랄|라벤더|아이보리|청록|하늘빛|"
        r"그레이|레드|블루|그린|퍼플|브라운|라임|옐로우|바이올렛|블랙|화이트|"
        r"\b(?:red|blue|green|yellow|purple|pink|orange|black|white|gr[ae]y|violet|navy|gold|golden|"
        r"lime|khaki|silver|olive|burgundy|coral|lavender|ivory|teal|brown|mint|beige)(?:\b|(?=으?로|톤))|"
        r"\b(?:colou?r|image|photo|picture|background|theme|style|brighter|darker|move|delete|add)\b",
        text, re.IGNORECASE,
    )


def unique_items(items):
    """Match stable IDs first. A repeated name or title cannot identify a person or card."""
    result = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        for field in ("id", "courseId", "key", "name", "who", "title", "label"):
            value = item.get(field)
            if isinstance(value, str) and value.strip():
                token = (field, value)
                result[token] = None if token in result else item
                break
    return result


def retain_photos(old, new, allowed, key=""):
    """Only reattach still-approved photos to a confidently identified item."""
    if isinstance(old, dict) and isinstance(new, dict):
        if any(old.get(field) != new.get(field) for field in ("name", "who")):
            return new  # even a stable parent can have a new person
        for name, value in old.items():
            if name in new or name in IMAGE_KEYS:
                kept = retain_photos(value, new.get(name), allowed, name)
                if kept is not None:
                    new[name] = kept
    elif isinstance(old, list) and isinstance(new, list):
        previous = unique_items(old)
        for token, item in unique_items(new).items():
            original = previous.get(token)
            if original is not None and item is not None:
                retain_photos(original, item, allowed)
    elif (key in IMAGE_KEYS and isinstance(old, str) and old in allowed
          and old.startswith(("asset_stock_", "asset_upload_"))):
        return old
    return new
