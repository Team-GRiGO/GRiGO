"""Keep explicit design choices on copy edits without assigning a photo by position."""

import copy
import re
from collections import Counter

from packages.sitespec import IMAGE_KEYS


WORDING = (
    r"제목|타이틀|부제|문구|문장|카피|텍스트|말투|맞춤법|오탈자|오타|설명|"
    r"\b(?:title|headline|copy|wording|text|typos?|spelling|description)\b"
)
KEEP = "그대로|유지|건드리지|바꾸지|손대지|변경하지|수정하지|놔두"
KEEP_WORDING = re.compile(
    rf"(?:{WORDING})\s*(?:은|는|을|를|만|도)?\s*(?:{KEEP})|"
    rf"\b(?:keep|preserve|leave)\s+(?:the\s+)?(?:{WORDING})",
    re.IGNORECASE,
)
PHOTO = (
    r"(?:사진|이미지|그림|배경|포토|로고|프로필|아바타|아이콘|썸네일|일러스트|갤러리|캡처|스크린샷|"
    r"(?<![a-z])(?:image|photo|picture|background|logo|avatar|icon|thumbnail|illustration|screenshot)s?(?![a-z]))"
)
PHOTOS = rf"{PHOTO}(?:들|색)?(?:\s*(?:(?:과|와|이랑|랑|하고|및|,|and)\s*)?{PHOTO}(?:들|색)?)*"
VISUAL_ACTION = r"바꿔|바꾸|교체|변경|수정|삭제|제거|추가|지워|고쳐"
REPLACEMENT = r"(?:(?:다른|새)\s*(?:걸로|것으로)\s*)?"
# Negating preservation is a request to change a photo; negating removal is not.
NEGATED_KEEP = (
    rf"{PHOTOS}\s*(?:은|는|을|를|도|만)?\s*"
    rf"(?:(?:그대로\s*(?:쓰지|사용하지|두지|유지하지|놔두지)|유지하지|(?:그냥\s*)?놔두지)"
    rf"\s*(?:(?:말고|않고)\s*{REPLACEMENT}(?:{VISUAL_ACTION})|마세요|마요|말아(?:주세요|줘요?)?)"
    rf"|(?:그대로|지우지|빼지)\s*말고\s*{REPLACEMENT}(?:{VISUAL_ACTION}))"
)
NOT_ONLY = rf"{PHOTOS}\s*만\s*(?:바꾸지|수정하지|변경하지)\s*말고[^.!?\n]{{0,40}}?도\s*(?:(?:쉽게|다르게|새로|같이|함께)\s*)?(?:바꿔|바꾸|변경|수정|고쳐)"
KEEP_PHOTOS = re.compile(
    rf"{PHOTOS}\s*(?:은|는|을|를|만|도)?\s*(?:(?:절대|그냥)\s*)?(?:{KEEP}|빼지|지우지|(?:삭제|제거|수정|교체|변경)(?:하지|\s*없이)|말고)(?!\s*(?:하지|두지|쓰지|사용하지|유지하지|지)\s*(?:말고|않고|마세요|마요|말아))|"
    rf"\b(?:keep|preserve|leave|(?:don['’]t|do not) (?:change|touch)|without\s+(?:changing|removing|editing|replacing))\s+(?:(?:the|my|all|these|current)\s+)*{PHOTOS}",
    re.IGNORECASE,
)
# Quoted replacement text can itself mention a colour or a photo. The apostrophe in "don't" opens no quote.
QUOTED = re.compile(r"""(?<![A-Za-z])["'“‘][^"'”’\n]+["'”’]""")


# Mask only a noun modifying copy, leaving other coordinated visual targets intact.
COPY_MODIFIER = re.compile(
    rf"(?:로고|프로필|아이콘)\s*(?=문구|설명|제목|텍스트)|"
    r"\b(?:logo|profile|icon)\s+(?=(?:text|description|title|wording)\b)", re.IGNORECASE,
)
# Scope the alternative to the named object, not to a later clause about another object.
PHOTO_ALTERNATIVE = re.compile(
    rf"{PHOTO}\s*(?:은|는|을|를)?\s*(?:말고\s*단색으로\s*(?:바꿔|바꾸|변경)|"
    r"(?:바꾸지|교체하지|변경하지)\s*말고\s*(?:삭제해|제거해|지워))"
)


def asks_about_photos(request):
    text = COPY_MODIFIER.sub("", QUOTED.sub("", request))
    if PHOTO_ALTERNATIVE.search(text) or re.search(NEGATED_KEEP, text, re.IGNORECASE):
        return True
    # "Not only the photo, change the title too" is not a request to keep the photo.
    if re.search(NOT_ONLY, text, re.IGNORECASE):
        return True
    return bool(re.search(PHOTO, KEEP_PHOTOS.sub("", text), re.IGNORECASE))


def copy_only(request):
    """Ambiguous requests are left to the model and the normal section checks."""
    text = COPY_MODIFIER.sub("", QUOTED.sub("", request))
    if not re.search(WORDING, text, re.IGNORECASE) or KEEP_WORDING.search(text):
        return False
    # A photo noun can qualify copy ("logo text"), without asking to alter the logo.
    # But an explicit visual action must not be overridden by the copy-only guard.
    direct = rf"{PHOTOS}\s*(?:은|는|을|를|도|만)?\s*{REPLACEMENT}(?:{VISUAL_ACTION})"
    coordinated = rf"(?:{PHOTOS}\s*(?:와|과|및|랑|이랑)\s*(?:{WORDING})|(?:{WORDING})\s*(?:와|과|및|랑|이랑)\s*{PHOTOS})"
    visual_text = KEEP_PHOTOS.sub("", text)
    if PHOTO_ALTERNATIVE.search(text) or re.search(NEGATED_KEEP, text, re.IGNORECASE) or re.search(NOT_ONLY, text, re.IGNORECASE) or asks_about_photos(request) and re.search(
        rf"{direct}|{coordinated}|\b(?:change|replace|remove|delete|add)\s+(?:(?:the|my|all|these|current)\s+)*{PHOTOS}",
        visual_text, re.IGNORECASE,
    ):
        return False
    text = visual_text
    # Mixed requests (e.g. title and background) must keep their visual edits.
    return not re.search(
        r"사진|이미지|그림|배경|포토|색|컬러|밝|어둡|어둬|명도|채도|대비|톤|느낌|분위기|디자인|스타일|테마|진하|진한|연하|연한|화사|선명|옅게|"
        r"파랗|파란|파랑|빨갛|빨간|빨강|초록|노랗|노란|노랑|보라|분홍|핑크|주황|검정|검은|검게|"
        r"하양|하얗|하얀|흰색|남색|회색|민트|베이지|네이비|#[0-9a-f]{6}|순서|삭제|제거|추가|삽입|옮겨|바꾸고|그리고|"
        r"오렌지|골드|연두|카키|황금|은빛|금빛|실버|올리브|버건디|코랄|라벤더|아이보리|청록|하늘빛|"
        r"그레이|레드|블루|그린|퍼플|브라운|라임|옐로우|바이올렛|블랙|화이트|"
        r"\b(?:red|blue|green|yellow|purple|pink|orange|black|white|gr[ae]y|violet|navy|gold|golden|"
        r"lime|khaki|silver|olive|burgundy|coral|lavender|ivory|teal|brown|mint|beige)(?:\b|(?=으?로|톤))|"
        r"\b(?:colou?rs?|images?|photos?|pictures?|backgrounds?|themes?|styles?|brighter|darker|move|delete|add)\b",
        text, re.IGNORECASE,
    )


def unique_items(items):
    """Match stable IDs first. A repeated name or title cannot identify a person or card.

    courseId is no identity: the server numbers it by position.
    """
    result = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        for field in ("id", "key", "name", "who", "title", "label", "card"):
            value = item.get(field)
            if isinstance(value, str) and value.strip():
                token = (field, value)
                result[token] = None if token in result else item
                break
    return result


def lost_photos(old, new, person=False):
    """(photo, person) for each owner photo gone from its place. person: its item names someone else now, or nobody."""
    if isinstance(old, str):
        if old != new and old.startswith(("asset_stock_", "asset_upload_")):
            yield old, person
    elif isinstance(old, dict):
        new = new if isinstance(new, dict) else {}
        person = person or any(old.get(field) != new.get(field) for field in ("name", "who"))
        for name, value in old.items():
            yield from lost_photos(value, new.get(name), person)
    elif isinstance(old, list):
        new = new if isinstance(new, list) else []
        previous, current = unique_items(old), unique_items(new)
        matched = {id(previous[t]): item for t, item in current.items() if item is not None and previous.get(t) is not None}
        # shortcut: photos swapped between two renamed cards look unchanged, compare slots once cards have stable IDs.
        taken = {id(item) for item in matched.values()}
        # A surviving card can be renamed at the same time as another card is deleted.
        # Match only complete, unique photo sets; never guess identity from list position.
        # courseId is assigned by the server according to position, not card identity.
        if 0 < len(new) < len(old):
            def by_photos(items, used):
                result = {}
                for item in items:
                    if not isinstance(item, dict) or id(item) in used:
                        continue
                    photos = tuple(sorted(owner_photos(item)))
                    if photos:
                        key = photos
                        result[key] = None if key in result else item
                return result

            def non_copy_fields(card):
                fields = {k: v for k, v in card.items() if k not in {"title", "label", "description", "courseId"}}
                button = fields.get("button")
                if isinstance(button, dict) and isinstance(button.get("label"), str):
                    fields["button"] = {k: v for k, v in button.items() if k != "label"}
                return fields

            before, after = by_photos(old, matched), by_photos(new, taken)
            for key, item in after.items():
                original = before.get(key)
                if item is not None and original is not None and non_copy_fields(item) == non_copy_fields(original):
                    matched[id(original)] = item
                    taken.add(id(item))
        rest = Counter(p for item in new if id(item) not in taken for p in owner_photos(item))
        # An item without any identity still counts as kept if it is unchanged.
        deleted = 0 < len(new) < len(old) and all(
            id(item) in taken or isinstance(item, dict) and item in old for item in new)
        for item in old:
            if id(item) in matched:
                yield from lost_photos(item, matched[id(item)], person)
            elif not deleted:
                for photo, someone in lost_photos(item, None, person):
                    if rest[photo]:
                        rest[photo] -= 1
                    else:
                        yield photo, someone


def owner_photos(value):
    return [photo for photo, _ in lost_photos(value, None)]


def retain_photos(old, new, allowed, key=""):
    """Only reattach still-approved photos to a confidently identified item."""
    if isinstance(old, dict) and "kind" in old and (not isinstance(new, dict) or old["kind"] != new.get("kind")):
        # Each kind has its own fields, so a photo only fits back with its whole object.
        photos = set(owner_photos(old))
        return copy.deepcopy(old) if photos and photos <= set(allowed) else new
    if isinstance(old, dict) and isinstance(new, dict):
        if any(old.get(field) != new.get(field) for field in ("name", "who")):
            return new  # even a stable parent can have a new person
        for name, value in old.items():
            if name in new or name in IMAGE_KEYS or isinstance(value, dict) and "kind" in value:
                kept = retain_photos(value, new.get(name), allowed, name)
                if kept is not None:
                    if isinstance(value, str) and name in IMAGE_KEYS and kept != new.get(name) and "alt" in old:
                        new["alt"] = old["alt"]  # alt describes the photo it came with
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
