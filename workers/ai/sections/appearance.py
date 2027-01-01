"""Keep explicit design choices on copy edits without assigning a photo by position."""

import re

from packages.sitespec import IMAGE_KEYS


def copy_only(request):
    """Ambiguous requests are left to the model and the normal section checks."""
    # Quoted replacement text can itself mention a colour or a photo.
    text = re.sub(r"""["'“‘][^"'”’\n]+["'”’]""", "", request)
    wording = re.search(
        r"제목|타이틀|부제|문구|문장|카피|텍스트|말투|맞춤법|오탈자|오타|설명|"
        r"\b(?:title|headline|copy|wording|text|typos?|spelling|description)\b", text, re.IGNORECASE
    )
    if not wording:
        return False
    # Mixed requests (e.g. title and background) must keep their visual edits.
    return not re.search(
        r"사진|이미지|그림|배경|포토|색|컬러|밝|어둡|어둬|명도|채도|대비|톤|느낌|분위기|디자인|스타일|"
        r"파랗|파란|빨갛|빨간|초록|노랗|노란|#[0-9a-f]{6}|순서|삭제|제거|추가|삽입|옮겨|바꾸고|그리고|"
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
