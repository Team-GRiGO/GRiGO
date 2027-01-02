import hashlib
import json
import re
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    model_validator,
)

from packages.page_links import SiteButton, unique_buttons

ROOT = Path(__file__).resolve().parents[2]
DEMO = json.loads((ROOT / "fixtures/demo.json").read_text(encoding="utf8"))
A, B = DEMO["a"], DEMO["b"]
ID = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")]


def spec_hash(spec) -> str:
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()


def release_hash(spec, pages) -> str:
    # Preserve hashes of historical single-page versions.
    return spec_hash({"spec": spec, "pages": pages}) if pages else spec_hash(spec)


class InvalidOutput(RuntimeError):
    """The model answered, but no answer matched Landing."""


class NotPageRequest(RuntimeError):
    """The message did not ask for a page, so the model made none."""


class GenerationTimeout(RuntimeError):
    """The model did not answer in time."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Block(Strict):
    id: ID
    type: Literal["heading", "card", "button", "text"]
    text: str = Field(min_length=1, max_length=400)
    targetId: ID | None = None


SITE_NAME = r"^[^<>\x00-\x1f\x7f]+$"
SiteName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20, pattern=SITE_NAME)]


def site_name(text: str) -> str:
    """The start of free text as a valid SiteName."""
    return re.sub(r"[<>\x00-\x1f\x7f]+", " ", text).strip()[:20].strip() or "내 사이트"


def plain(limit):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=limit, pattern=SITE_NAME)]


# Questions no form may ask, whoever wrote it.
SECRETS = re.compile(r"주민(등록)?번호|외국인등록번호|여권번호|면허(증)?번호|비밀번호|패스워드|password|카드번호|cvc|cvv", re.IGNORECASE)
# The target of a button that opens the form.
APPLY = "open-apply"


class FormField(Strict):
    id: ID
    type: Literal["text", "long", "phone", "email", "choice"]
    label: plain(40)
    required: bool
    options: list[plain(40)] | None = Field(default=None, min_length=2, max_length=10)

    @model_validator(mode="after")
    def validate_field(self):
        if (self.type == "choice") != (self.options is not None):
            raise ValueError("options are for choice only")
        if self.options and len(set(self.options)) != len(self.options):
            raise ValueError("duplicate option")
        if SECRETS.search(re.sub(r"\s", "", self.label)):
            raise ValueError("this question is not allowed")
        return self


class FormConfig(Strict):
    """What visitors fill in to ask, get advice, request a quote or join. packages/forms.py takes the answers."""

    title: plain(40)
    # Shown to visitors as the reason their answers are collected.
    purpose: plain(100)
    submitLabel: plain(20)
    doneMessage: plain(200)
    fields: list[FormField] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def validate_form(self):
        ids = {f.id for f in self.fields}
        if len(ids) != len(self.fields) or "consent" in ids:
            raise ValueError("duplicate field")
        if not any(f.type in ("phone", "email") and f.required for f in self.fields):
            raise ValueError("a required phone or email is needed to reply")
        return self


class Landing(Strict):
    siteName: SiteName | None = None
    schemaVersion: Literal[1]
    pageType: Literal["landing"]
    blocks: list[Block] = Field(min_length=1, max_length=20)
    form: FormConfig | None = None
    links: list[SiteButton] | None = Field(default=None, max_length=12, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def validate_blocks(self):
        unique_buttons(self)
        targets = {b.id for b in self.blocks if b.type != "button"}
        if len({b.id for b in self.blocks}) != len(self.blocks):
            raise ValueError("duplicate block")
        for b in self.blocks:
            if "<" in b.text or ">" in b.text:
                raise ValueError("plain text only")
            if b.type == "button" and b.targetId not in targets | ({APPLY} if self.form else set()):
                raise ValueError("missing internal target")
            if b.type != "button" and b.targetId is not None:
                raise ValueError("only buttons link")
        return self


# A part the founder took off: a place in props ("cards.0.title") or a decoration ("cards.0@site-icon.0").
# packages/renderer/section-parts.js names them. One that no longer matches is ignored.
PartKey = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]*(@[A-Za-z0-9_-]+\.[0-9]+)?$", min_length=1, max_length=120)]
# A part picked for an edit request, with its section: "el_001/cards.0.title". "el_001/" is the whole section.
PickedPart = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}/[A-Za-z0-9_.-]*(@[A-Za-z0-9_-]+\.[0-9]+)?$", max_length=190)]
BRAND_COLOR = r"^#[0-9A-F]{6}$"
BACKGROUND = r"^(?:white|gray|tint|#[0-9A-F]{6})$"
IMAGE_KEYS = {"image", "images", "backgroundImage", "photo", "avatar", "avatars", "logo"}
IMAGE_ID = re.compile(r"asset_[A-Za-z0-9_-]+")


class Section(Strict):
    """One section of a component page. The component catalog defines its props."""

    id: ID
    type: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Za-z]{2,39}$")]
    variant: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z-]{1,39}$")]
    props: dict[str, Any]
    # Left out when unset, so that request hashes from before it existed still match.
    hidden: list[PartKey] | None = Field(default=None, min_length=1, max_length=200, exclude_if=lambda value: value is None)
    # Keep old request digests unchanged, including model_dump() in edit/publish.
    background: Annotated[str, StringConstraints(pattern=BACKGROUND)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


STANDARD_SECTION_LIMIT = 9
PHOTO_SECTION_LIMIT = 12


def section_limit(page_set):
    return PHOTO_SECTION_LIMIT if page_set == "photo" else STANDARD_SECTION_LIMIT


class Sections(Strict):
    """A page made of component sections. workers/ai/sections checks the props."""

    schemaVersion: Literal[2]
    pageType: Literal["landing"]
    siteName: SiteName
    theme: Literal["clean-blue", "warm-paper", "bold-mono"]
    tone: Literal["haeyo", "hapnida"] | None = None
    font: Literal["jua", "paperlogy", "wanted-sans", "maru-buri", "pretendard"] | None = None
    brandColor: Annotated[str, StringConstraints(pattern=BRAND_COLOR)] | None = None
    fill: Literal["gradient", "solid"] | None = None
    space: Literal["narrow", "normal", "wide"] | None = None
    # Keep legacy request hashes unchanged when a set was not selected.
    set: Literal["photo"] | None = Field(default=None, exclude_if=lambda value: value is None)
    blocks: list[Section] = Field(min_length=1, max_length=PHOTO_SECTION_LIMIT)
    model_config = ConfigDict(json_schema_extra={
        "if": {"required": ["set"], "properties": {"set": {"const": "photo"}}},
        "else": {"properties": {"blocks": {"maxItems": STANDARD_SECTION_LIMIT}}},
    })
    form: FormConfig | None = None
    links: list[SiteButton] | None = Field(default=None, max_length=12, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def validate_sections(self):
        if len(self.blocks) > section_limit(self.set):
            raise ValueError("more than nine sections requires a set")
        unique_buttons(self)
        if len({b.id for b in self.blocks}) != len(self.blocks):
            raise ValueError("duplicate section")
        if len(json.dumps([b.props for b in self.blocks])) > 100_000:
            raise ValueError("page too large")
        return self


Page = Annotated[Landing | Sections, Field(discriminator="schemaVersion")]
PAGE = TypeAdapter(Page)
# Only words and approved replacements in existing photo slots are editable.
WORDS = set(
    "accent alt amount body business copyright description eyebrow field hours items"
    " kicker label line line1 line2 meta name note notice original phone quote role"
    " round source tab tag text title value who".split()
)
PHOTO_WORDS = WORDS | {"answer", "question", "period", "monthly", "monthlyLabel", "until"}


def reworded(old, new, key="", *, words=WORDS, allow_image=None, hero=False, personal=False):
    """Preserve shape and navigation, even inside nested cards and arrays."""
    if type(old) is not type(new):
        return False
    if isinstance(old, dict):
        return old.keys() == new.keys() and all(
            reworded(old[k], new[k], k, words=words, allow_image=allow_image, hero=hero,
                     personal=personal or k in {"logo", "avatar", "avatars", "instructor"})
            for k in old
        )
    if isinstance(old, list):
        return len(old) == len(new) and all(
            reworded(a, b, key, words=words, allow_image=allow_image, hero=hero, personal=personal)
            for a, b in zip(old, new)
        )
    if isinstance(old, str) and key in IMAGE_KEYS and old != new:
        return bool(
            allow_image and IMAGE_ID.fullmatch(old) and IMAGE_ID.fullmatch(new)
            and allow_image(new, hero=hero or key == "backgroundImage", personal=personal)
        )
    if isinstance(old, str) and key in words and old.strip():
        return bool(new.strip()) and len(new) <= 400 and not set("<>") & (set(new) - set(old))
    return old == new


def section_edits(original: dict, spec: dict, *, allow_image=None) -> bool:
    """The header and hero stay on top and the footer at the bottom. Any part may be hidden or shown again."""
    old, new = original["blocks"], spec["blocks"]
    top = [b["id"] for b in old if b["type"].startswith(("SiteHeader", "Hero", "SlideHero"))]
    end = [b["id"] for b in old if b["type"].startswith("SiteFooter")]
    ids = [b["id"] for b in new]
    known = {b["id"]: b for b in old}
    look = lambda page: {k: v for k, v in page.items() if k not in {"blocks", "siteName", "form", "brandColor", "links"}}

    def valid(value, pattern):
        return value is None or (isinstance(value, str) and re.fullmatch(pattern, value) is not None)

    return (
        look(original) == look(spec)
        and valid(spec.get("brandColor"), BRAND_COLOR)
        and ids[: len(top)] == top
        and ids[len(ids) - len(end) :] == end
        and len(ids) > len(top) + len(end)
        and len(set(ids)) == len(ids)
        and all(
            b["id"] in known
            and (b["type"], b["variant"]) == (known[b["id"]]["type"], known[b["id"]]["variant"])
            and valid(b.get("background"), BACKGROUND)
            and reworded(
                known[b["id"]]["props"], b["props"], allow_image=allow_image,
                hero=b["type"].startswith(("Hero", "SlideHero")),
                personal=b["type"] in {"LogoMarquee", "CaseCards"},
                words=PHOTO_WORDS if original.get("set") == "photo" else WORDS,
            )
            for b in new
        )
    )


def within_edits(original: dict, spec: dict, *, allow_image=None) -> bool:
    """Whether spec only moves, removes, rewords or hides parts of blocks of original."""
    if "siteName" in spec:
        name = spec["siteName"]
        if (not isinstance(name, str) or not name.strip() or len(name) > 20
                or any(char in "<>" or ord(char) < 32 or ord(char) == 127 for char in name)):
            return False
    if original["schemaVersion"] != spec["schemaVersion"]:
        return False
    if spec["schemaVersion"] == 2:
        return section_edits(original, spec, allow_image=allow_image)
    allowed = {b["id"]: (b["type"], b.get("targetId")) for b in original["blocks"]}
    # The founder may also add the button that opens the form, or point one at it.
    return all(
        allowed.get(b["id"]) == (b["type"], b.get("targetId"))
        or (b["type"] == "button" and b.get("targetId") == APPLY and allowed.get(b["id"], ("button",))[0] == "button")
        for b in spec["blocks"]
    )


def has_unknown_feature(value) -> bool:
    """Whether a button opens a feature that is not registered. Other targets are parts of the page."""
    if isinstance(value, dict):
        return any(
            bool(v) and v != APPLY and (k == "action" or k == "target" and v.startswith("open-"))
            if isinstance(v, str) else has_unknown_feature(v)
            for k, v in value.items()
        )
    return isinstance(value, list) and any(map(has_unknown_feature, value))


class ExistingPage(Strict):
    """Founder B's existing site supports an application button."""

    schemaVersion: Literal[1]
    blocks: list[Block] = Field(min_length=1)
