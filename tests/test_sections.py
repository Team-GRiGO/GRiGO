import json
import re
import random
from copy import deepcopy
from inspect import signature
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from main import app
from pydantic import ValidationError
from runtime import app as runtime

from packages.sitespec import PAGE, A, NotPageRequest, site_name, within_edits
from workers.ai import provider

COMPONENTS = Path(__file__).resolve().parents[1] / "workers/ai/sections/components"
components = pytest.mark.skipif(
    not (COMPONENTS / "catalog.json").exists(), reason="private components missing"
)
SITE = "/v1/sites/founder-a/"
AUTH = {"Authorization": "Bearer dev-a"}
control = TestClient(app)


@pytest.fixture
def page():
    kinds = ["SiteHeader", "HeroFull", "CategoryCards", "ClassCards", "SiteFooter"]
    blocks = [
        {"id": f"el_{i}", "type": kind, "variant": "basic", "props": {}}
        for i, kind in enumerate(kinds)
    ]
    button = {
        "label": "보기",
        "target": "ClassCards",
        "icon": "star",
        "kind": "link",
        "url": "/a",
    }
    blocks[2]["props"] = {
        "title": "수업",
        "cards": [{"description": "소개", "image": "asset_a", "button": button}],
    }
    return {
        "schemaVersion": 2,
        "pageType": "landing",
        "siteName": "공방",
        "theme": "clean-blue",
        "brandColor": "#ABC123",
        "blocks": blocks,
    }


def test_sections(page):
    assert PAGE.validate_python(page).model_dump(exclude_none=True) == page
    blocks = page["blocks"]
    extra = [dict(blocks[2], id=f"more{i}") for i in range(5)]
    for change in (
        {"blocks": [*blocks, blocks[2]]},
        {"blocks": blocks[:-1] + extra + blocks[-1:]},
        {"brandColor": "#abc123"},
        {"brandColor": "#ABC"},
        {"brandColor": "ABC123"},
        {"brandColor": "#ABCDEG"},
        {"fill": "striped"},
        {"space": "huge"},
        {"unknown": True},
    ):
        with pytest.raises(ValidationError):
            PAGE.validate_python(page | change)


@pytest.mark.parametrize("fill", ["gradient", "solid"])
@pytest.mark.parametrize("space", ["narrow", "normal", "wide"])
def test_section_style(page, fill, space):
    styled = dict(page, fill=fill, space=space)
    assert PAGE.validate_python(styled).model_dump(exclude_none=True) == styled
    assert not within_edits(styled, dict(styled, theme="warm-paper"))
    assert not within_edits(styled, dict(styled, fill="solid" if fill == "gradient" else "gradient"))
    assert not within_edits(styled, dict(styled, space="wide" if space == "normal" else "normal"))


@pytest.mark.parametrize(
    ("text", "name"),
    [("동네 빵집\n대표 메뉴 세 가지", "동네 빵집 대표 메뉴 세 가지"), ("<b>꽃집</b>", "b 꽃집 /b"), ("<>\n", "내 사이트"), ("가" * 19 + "\n나", "가" * 19)],
)
def test_site_name_from_free_text(page, text, name):
    assert site_name(text) == name
    assert PAGE.validate_python({**page, "siteName": site_name(text)})


@components
def test_shape(page, monkeypatch):
    from workers.ai.sections import colors

    monkeypatch.setattr(colors, "random", random.Random(42))
    themes, fills, spaces = set(), set(), set()
    for _ in range(200):
        styled = page.copy()
        colors.shape(styled, "코딩 학원 소개 페이지")
        themes.add(styled["theme"])
        fills.add(styled["fill"])
        spaces.add(styled["space"])
    assert themes == {"clean-blue", "warm-paper", "bold-mono"}
    assert fills == {"gradient", "solid"}
    assert spaces == {"narrow", "normal", "wide"}


@components
@pytest.mark.parametrize("prompt, key, value", [
    ("모서리는 각지게", "theme", "warm-paper"),
    ("차분한 분위기", "theme", "warm-paper"),
    ("단색으로", "fill", "solid"),
    ("그라데이션 없이", "fill", "solid"),
    ("그라데이션으로", "fill", "gradient"),
])
def test_shape_request(page, monkeypatch, prompt, key, value):
    from workers.ai.sections import colors

    monkeypatch.setattr(colors, "random", random.Random(42))
    for _ in range(20):
        styled = dict(page, theme="warm-paper")
        colors.shape(styled, prompt)
        assert styled[key] == value


@pytest.mark.parametrize(
    "order, allowed",
    [
        ("01324", True),
        ("0134", True),
        ("012234", False),
        ("014", False),
        ("10234", False),
        ("02134", False),
        ("01243", False),
        ("1234", False),
        ("0234", False),
        ("0123", False),
    ],
)
def test_order(page, order, allowed):
    blocks = [page["blocks"][int(i)] for i in order]
    assert within_edits(page, dict(page, blocks=blocks)) is allowed


def test_hand_edits(page):
    edited = deepcopy(page)
    section = edited["blocks"][2]
    props = section["props"]
    cards = props["cards"]
    button = cards[0]["button"]
    props["title"] = "새 수업"
    cards[0]["description"] = "가" * 400
    button["label"] = "신청"
    edited["siteName"] = "학교"
    assert within_edits(page, edited)
    for obj, key, value in (
        (edited, "siteName", "<학교>"),
        (edited, "brandColor", "#11223Z"),
        (section, "type", "OtherCards"),
        (section, "variant", "wide"),
        (section, "id", "unknown"),
        (cards[0], "image", "asset_b"),
        *((button, k, "other") for k in ("target", "icon", "kind", "url")),
        *((props, "title", t) for t in ("", "  ", "가" * 401, "<글", "글>")),
        (props, "cards", []),
        (props, "cards", cards * 2),
    ):
        old, obj[key] = obj[key], value
        assert not within_edits(page, edited), (key, value)
        obj[key] = old
    props["text"] = "추가"
    assert not within_edits(page, edited)
    del props["text"], props["title"]
    assert not within_edits(page, edited)
    assert not within_edits(A["spec"], page)
    assert not within_edits(page, A["spec"])


def test_hidden_parts(page):
    """뺀 부분은 이름만 적는다. 다시 넣는 것도 손으로 고친 것이다."""
    def hide(*parts):
        edited = deepcopy(page)
        edited["blocks"][2]["hidden"] = list(parts)
        return edited

    edited = hide("title", "cards.0", "cards.0@site-icon.1", "@site-visual.0")
    assert PAGE.validate_python(edited).blocks[2].hidden == edited["blocks"][2]["hidden"]
    assert within_edits(page, edited)
    assert within_edits(edited, page)
    for bad in ("", "<b>", "제목", "cards.0@site-icon", "a" * 121):
        with pytest.raises(ValidationError):
            PAGE.validate_python(hide(bad))
    with pytest.raises(ValidationError):
        PAGE.validate_python(hide())


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT", raising=False)


def post(path, body):
    return control.post(
        SITE + path, headers={**AUTH, "Idempotency-Key": path}, json=body
    )


def read(created):
    assert created.status_code == 202
    path = SITE + "generations/" + created.json()["jobId"]
    job = control.get(path, headers=AUTH).json()
    assert job["status"] == "succeeded"
    return job


def test_default_generation():
    assert (
        read(post("generations", {"prompt": A["prompt"]}))["spec"]["schemaVersion"] == 1
    )


@pytest.fixture
def draft(monkeypatch):
    monkeypatch.setenv("GRIGO_SECTIONS", "1")
    job = read(post("generations", {"prompt": A["prompt"]}))
    assert job["spec"]["schemaVersion"] == 2
    return {k: job[k] for k in ("jobId", "revision", "spec")}


def save(draft):
    version = control.get(SITE + "draft", headers=AUTH).json()["version"]
    return post("draft", dict(draft, version=version))


def test_keys_sent_before_hidden_existed_still_match(page):
    """배포 전에 접수된 수정과 공개 요청을 같은 키로 다시 보내면 409가 아니라 처음 결과가 온다."""
    from packages.local import db, put
    from packages.sitespec import spec_hash

    unset = dict.fromkeys(("tone", "font", "brandColor", "fill", "space", "form"))
    before = {**unset, **deepcopy(page)}  # hidden이 없던 서버가 계산하던 모양
    edit = {"revision": 1, "spec": page, "request": "제목 바꿔줘"}
    publish = {"jobId": "job", "revision": 1, "spec": page, "pages": [{"path": "about", "title": "소개", "spec": page}]}
    with db() as c:
        put(c, "founder-a", "job-key", "generations/job/edits", {
            "digest": spec_hash({"jobId": "job", **edit, "selected": None, "spec": before}),
            "result": {"jobId": "first", "status": "running"}})
        put(c, "founder-a", "release-key", "releases", {
            "digest": spec_hash({**publish, "spec": before, "pages": [{**publish["pages"][0], "spec": before}]}),
            "result": {"requestId": "first", "status": "pending"}})
    again = post("generations/job/edits", edit)
    assert (again.status_code, again.json().get("jobId")) == (202, "first")
    again = post("releases", publish)
    assert (again.status_code, again.json().get("requestId")) == (202, "first")
    # 뺀 부분이 든 요청은 다른 요청이다.
    changed = deepcopy(page)
    changed["blocks"][2]["hidden"] = ["title"]
    assert post("generations/job/edits", {**edit, "spec": changed}).status_code == 409
    assert post("releases", {**publish, "spec": changed}).status_code == 409


@components
def test_publish(draft):
    draft["spec"]["blocks"][1]["props"]["title"]["line1"] = "새 수업"
    saved = save(draft)
    assert saved.status_code == 200 and saved.json()["spec"] == draft["spec"]
    assert post("releases", draft).status_code == 202
    assert TestClient(runtime).get("/sites/founder-a").json()["spec"] == draft["spec"]


@components
def test_button_target(draft):
    draft["spec"]["blocks"][1]["props"]["secondaryButton"]["target"] = "AboutSection"
    assert save(draft).status_code == 422
    assert post("releases", draft).status_code == 422


@components
def test_edit_job(draft):
    body = {"spec": draft["spec"], "revision": draft["revision"], "request": "짧게"}
    done = read(post(f"generations/{draft['jobId']}/edits", body))
    assert done["jobId"] != draft["jobId"]
    assert done["spec"]["schemaVersion"] == 2


@components
@pytest.mark.parametrize("candidates", [{}, {"asset_stock_reviewed": "배경"}])
def test_repair_withheld_full_hero_without_eligible_background(reply, page, monkeypatch, candidates):
    from workers.ai.sections import edit

    monkeypatch.setattr(edit.photos, "find", lambda _: candidates)
    monkeypatch.setattr(edit.compose, "can_be_hero_background", lambda _: False)
    monkeypatch.setattr(edit, "edit_choices", lambda _: candidates)
    page["blocks"] = reply["blocks"]
    held = page["blocks"][1]
    held.update(type="HeroFull", variant="background",
                props={"backgroundImage": "asset_stock_held", "title": {"line1": "주말 데이터 수업"}})
    alternative = {
        "type": "HeroStats", "variant": "stats",
        "props": {
            "title": "주말 데이터 수업", "accent": "", "description": "직접 해 봐요.",
            "button": {"label": "자세히 보기", "action": "open-apply"},
            "visual": {"kind": "color"}, "stats": [],
        },
    }
    reply["answer"] = {"changes": [{"op": "replace", "id": held["id"], "section": alternative}]}
    fixed = edit.edit(deepcopy(page), "공용 사진을 모두 바꿔줘")["spec"]
    assert fixed["blocks"][1]["type"] == "HeroStats"
    assert "asset_stock_held" not in json.dumps(fixed)


def test_default_tokens():
    assert signature(provider.ask).parameters["tokens"].default == 4096


@pytest.mark.parametrize("color", ["white", "gray", "tint", "#0F191C", "#FCFFFA"])
def test_edit_colors_and_reset(page, color):
    changed = deepcopy(page)
    changed["brandColor"] = "#BADA55"
    changed["blocks"][2]["background"] = color
    assert within_edits(page, changed)
    assert PAGE.validate_python(changed).model_dump(exclude_none=True) == changed
    reset = deepcopy(page)
    reset.pop("brandColor")
    assert within_edits(changed, reset)


@pytest.mark.parametrize("color", ["#FFF", "#abcd12", "url(x)", "#00000000", "red", 12])
def test_invalid_colors(page, color):
    for key, block in [("brandColor", False), ("background", True)]:
        changed = deepcopy(page)
        (changed["blocks"][1] if block else changed)[key] = color
        assert not within_edits(page, changed)
        with pytest.raises(ValidationError):
            PAGE.validate_python(changed)


def test_old_edit_and_publish_digests(page):
    from jobs import Edit
    from releases import Edited
    from packages.sitespec import release_hash, spec_hash

    legacy = dict(page, font=None, tone=None, fill=None, space=None, form=None)
    assert Edit(revision=1, request="수정", spec=page).model_dump()["spec"] == legacy
    child = {"path": "more", "title": "더 보기", "spec": page}
    published = Edited(revision=1, jobId="j", spec=page, pages=[child])
    assert published.model_dump()["pages"][0]["spec"] == legacy
    assert release_hash(published.spec.model_dump(exclude_none=True), []) == spec_hash(page)
    changed = deepcopy(page)
    changed["blocks"][1]["background"] = "#FEEEDD"
    assert release_hash(changed, []) != spec_hash(page)


@pytest.fixture
def manual_draft(page, monkeypatch):
    monkeypatch.delenv("GRIGO_SECTIONS", raising=False)
    monkeypatch.setattr(provider, "generate", lambda *a, **kw: deepcopy(page))
    job = read(post("generations", {"prompt": A["prompt"]}))
    return {k: job[k] for k in ("jobId", "revision", "spec")}


def upload_image(owner="a", key="photo", text=False, *, purpose="editor"):
    import io
    from PIL import Image

    output = io.BytesIO()
    Image.new("RGB", (24, 12), "green").save(output, "PNG")
    reply = control.post(
        f"/v1/sites/founder-{owner}/files",
        headers={"Authorization": f"Bearer dev-{owner}", "Idempotency-Key": key},
        params={"name": "memo.txt"} if text else {"name": "photo.png", "purpose": purpose},
        content=b"secret" if text else output.getvalue(),
    )
    assert reply.status_code == 201
    return "asset_upload_" + reply.json()["fileId"]


def select_photo(draft, asset):
    draft["spec"]["blocks"][2]["props"]["cards"][0]["image"] = asset


def test_upload_requires_owner_and_image_slot(manual_draft, monkeypatch, tmp_path):
    from packages import stock_photos

    # Missing approval evidence must not depend on the local component checkout.
    monkeypatch.setattr(stock_photos, "ROOT", tmp_path / "missing-approval")
    draft = manual_draft
    own, other, text = upload_image(), upload_image("b"), upload_image(key="text", text=True)
    menu = SITE + "editor-images"
    listed = control.get(menu, headers=AUTH).json()["images"]
    assert [item["id"] for item in listed if item["source"] == "upload"] == [own]
    assert control.get(menu + "/" + own, headers={"Authorization": "Bearer dev-b"}).status_code == 403
    assert control.get(menu + "/" + other, headers=AUTH).status_code == 404
    for asset in (other, text, "asset_stock_", "asset_stock_unknown", "asset_upload_../", "https://outside.test/x"):
        select_photo(draft, asset)
        # A well-formed stock ID requires the receipt even on the first use.
        status = 503 if asset == "asset_stock_unknown" else 422
        assert save(draft).status_code == status
        assert post("releases", draft).status_code == status
        edit = dict(spec=draft["spec"], request="수정", revision=draft["revision"])
        assert post(f"generations/{draft['jobId']}/edits", edit).status_code == status
        pages = [dict(path="more", title="추가", spec=draft["spec"])]
        assert post("pages", dict(version=0, pages=pages)).status_code == status
    select_photo(draft, own)
    draft["spec"]["blocks"][2]["props"]["cards"][0]["button"]["url"] = own
    assert save(draft).status_code == 422


def test_published_image_revalidates_after_read_transaction(manual_draft, monkeypatch, tmp_path):
    import hashlib
    import sqlite3
    import files

    from packages import section_images

    photo = upload_image()
    select_photo(manual_draft, photo)
    assert save(manual_draft).status_code == 200
    assert post("releases", manual_draft).status_code == 202
    url = "/sites/founder-a/images/" + photo
    public = TestClient(runtime)
    calls = []
    lookup, read = section_images.image_digest, section_images._read

    def snapshot(conn, *args, **kwargs):
        assert conn.execute("PRAGMA query_only").fetchone()[0] == 1
        calls.append(conn)
        return lookup(conn, *args, **kwargs)

    def outside_transaction(*args):
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            calls[-1].execute("SELECT 1")
        return read(*args)

    monkeypatch.setattr(section_images, "image_digest", snapshot)
    monkeypatch.setattr(files, "image_digest", snapshot)
    monkeypatch.setattr(section_images, "_read", outside_transaction)
    first = public.get(url)
    assert first.status_code == 200 and first.headers["cache-control"] == "private, no-cache"
    etag = '"' + hashlib.sha256(first.content).hexdigest() + '"'
    assert first.headers["etag"] == etag
    assert public.get(url, headers={"If-None-Match": '"old"'}).content == first.content
    conditional = {"If-None-Match": etag}
    preview = control.get(SITE + "editor-images/" + photo, headers={**AUTH, **conditional})
    assert preview.content == first.content and "etag" not in preview.headers
    assert preview.headers["cache-control"] == "private, no-store"

    monkeypatch.setattr(section_images, "_read", lambda *_: pytest.fail("read on a cache hit"))
    for value in (etag, '"other", W/' + etag, "*"):
        cached = public.get(url, headers={"If-None-Match": value})
        assert cached.status_code == 304 and cached.content == b""
        assert cached.headers["etag"] == etag and cached.headers["cache-control"] == "private, no-cache"
    path = tmp_path / "files" / "founder-a" / photo.removeprefix("asset_upload_")
    path.rename(path.with_suffix(".away"))
    assert public.get(url, headers=conditional).status_code == 404
    path.with_suffix(".away").rename(path)
    monkeypatch.setattr(section_images, "_read", read)
    assert post("unpublish", {}).status_code == 200
    assert public.get(url, headers=conditional).status_code == 404


def test_batch_reclaims_unreferenced_before_limit_and_keeps_other_pages(manual_draft, monkeypatch):
    from packages import section_images
    from packages.local import db, put

    monkeypatch.setattr(section_images, "MAX_PINNED", 3)
    spare, preserved, first, second = [upload_image(key=f"img-{i}") for i in range(4)]
    with db() as conn:
        for asset in (spare, preserved):
            select_photo(manual_draft, asset)
            section_images.require_uploads(conn, "founder-a", manual_draft["spec"], pin=True)
        put(conn, "founder-a", "draft", "current", {"jobId": manual_draft["jobId"], "spec": manual_draft["spec"]})
    pages = []
    for index, asset in enumerate((first, second, preserved)):
        select_photo(manual_draft, asset)
        pages.append(dict(path=f"p{index}", title="A page", spec=deepcopy(manual_draft["spec"])))
    result = post("pages", dict(version=0, pages=pages))
    assert result.status_code == 200, result.text
    with db() as conn:
        assert set(section_images.pinned(conn, "founder-a")) == {first, second, preserved}


def test_expired_unused_pin_can_be_replaced_and_discarded_after_commit(manual_draft, monkeypatch):
    import files
    from packages import section_images
    from packages.local import db

    monkeypatch.setattr(files, "KEEP", 1)
    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    first = upload_image()
    select_photo(manual_draft, first)
    with db() as conn:
        section_images.require_uploads(conn, "founder-a", manual_draft["spec"], pin=True)
    monkeypatch.setattr(section_images, "MAX_PINNED", 2)
    second = upload_image(key="second")
    original = section_images.photo_path("founder-a", first)
    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    select_photo(manual_draft, second)
    assert save(manual_draft).status_code == 200
    with db() as conn:
        assert set(section_images.pinned(conn, "founder-a")) == {second}
    assert original.exists()
    upload_image(key="note", text=True)
    assert not original.exists()


def test_draft_return_to_original_recovers_capacity(manual_draft, monkeypatch):
    from packages import section_images
    from packages.local import db

    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    original = deepcopy(manual_draft)
    photo = upload_image()
    select_photo(manual_draft, photo)
    assert save(manual_draft).status_code == 200
    assert save(original).status_code == 200
    with db() as conn:
        assert not section_images.pinned(conn, "founder-a")
    new = upload_image(key="next")
    select_photo(manual_draft, new)
    assert save(manual_draft).status_code == 200
    # A temporary attachment is not lost when a draft releases its pin.
    assert control.get(SITE + "editor-images/" + photo, headers=AUTH).status_code == 200


@pytest.mark.parametrize("kind", [
    "release-history", "release-input", "published-pages", "job", "job-input", "draft", "page-drafts", "active",
])
def test_cleanup_keeps_history_and_unlinks_only_expired_files(kind, manual_draft, monkeypatch, tmp_path):
    import files
    from packages import section_images
    from packages.local import db, put

    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    monkeypatch.setattr(files, "KEEP", 1)
    asset = upload_image()
    select_photo(manual_draft, asset)
    assert save(manual_draft).status_code == 200
    folder = tmp_path / "files" / "founder-a"
    path = folder / asset.removeprefix("asset_upload_")
    upload_image(key="note", text=True)
    with db() as conn:
        put(conn, "founder-a", "draft", "current", None)
        put(conn, "founder-a", kind, "prior", {"spec": manual_draft["spec"]})
        assert asset in section_images.free_unused_pins(conn, "founder-a", expired=[])
        put(conn, "founder-a", kind, "prior", None)
        put(conn, "founder-b", kind, "prior", {"spec": manual_draft["spec"]})
    assert path.exists()
    upload_image(key="fresh")
    assert not path.exists()
    with db() as conn:
        assert asset not in section_images.pinned(conn, "founder-a")


def test_editor_photo_limit_preserves_pins_and_inflight_files(manual_draft, monkeypatch, tmp_path):
    from packages import section_images
    from packages.local import db

    assert section_images.MAX_PINNED == 50
    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    photo = upload_image()
    pending = upload_image(key="pending")
    select_photo(manual_draft, photo)
    assert save(manual_draft).status_code == 200
    folder = tmp_path / "files" / "founder-a"
    initial = {item.name: item.read_bytes() for item in folder.iterdir()}
    assert len(initial) == 2
    select_photo(manual_draft, pending)
    rejected = save(manual_draft)
    assert rejected.status_code == 409 and rejected.json()["detail"] == "SITE_IMAGE_LIMIT"
    assert post("pages", dict(version=0, pages=[dict(path="more", title="More", spec=manual_draft["spec"])])).status_code == 409
    # The stored idempotency result still works, but no additional image is written.
    assert upload_image() == photo
    rejected = control.post(
        SITE + "files", headers={**AUTH, "Idempotency-Key": "overflow"},
        params={"name": "new.webp", "purpose": "editor"}, content=next(iter(initial.values())),
    )
    assert rejected.status_code == 409 and rejected.json()["detail"] == "SITE_IMAGE_LIMIT"
    assert {item.name: item.read_bytes() for item in folder.iterdir()} == initial
    with db() as conn:
        assert set(section_images.pinned(conn, "founder-a")) == {photo}
    # Ordinary attachments can still be sent, but cannot bypass the selection cap.
    select_photo(manual_draft, upload_image(key="attached", purpose="attachment"))
    assert save(manual_draft).json()["detail"] == "SITE_IMAGE_LIMIT"
    select_photo(manual_draft, photo)
    assert post("releases", manual_draft).status_code == 202
    assert TestClient(runtime).get("/sites/founder-a/images/" + photo).status_code == 200
    assert upload_image(owner="b")
    assert upload_image(key="notes", text=True)


def test_fifty_recoverable_photos_do_not_exhaust_draft_slots(manual_draft):
    from packages import section_images
    from packages.local import db, put

    previous = [upload_image(key=f"old-{i}") for i in range(50)]
    with db() as conn:
        for index, photo in enumerate(previous):
            select_photo(manual_draft, photo)
            section_images.require_uploads(conn, "founder-a", manual_draft["spec"], pin=True)
            kind = ("job", "release-history", "release-input")[index % 3]
            put(conn, "founder-a", kind, f"old-{index}", {"spec": manual_draft["spec"]})
    newest = upload_image(key="next")
    select_photo(manual_draft, newest)
    assert save(manual_draft).status_code == 200
    assert control.get(SITE + "editor-images/" + previous[0], headers=AUTH).status_code == 200
    with db() as conn:
        assert set(section_images.pinned(conn, "founder-a")) == {*previous, newest}


@pytest.mark.parametrize("legacy", [True, False])
def test_retained_bytes_include_old_jobs_and_keep_ordinary_attachments(manual_draft, monkeypatch, legacy):
    from packages import section_images
    from packages.local import db, put

    assert section_images.MAX_PINNED_BYTES == 250_000_000
    original = deepcopy(manual_draft)
    first = upload_image()
    data = section_images.photo_path("founder-a", first).read_bytes()
    monkeypatch.setattr(section_images, "MAX_PINNED_BYTES", len(data))
    select_photo(manual_draft, first)
    assert save(manual_draft).status_code == 200
    with db() as conn:
        put(conn, "founder-a", "job", "old", {"spec": manual_draft["spec"]})
        if legacy:
            pins = section_images.pinned(conn, "founder-a")
            del pins[first]["size"]
            put(conn, "founder-a", "files", "editor", pins)
    assert save(original).status_code == 200
    rejected = control.post(
        SITE + "files", headers={**AUTH, "Idempotency-Key": "editor-overflow"},
        params={"name": "new.webp", "purpose": "editor"}, content=data,
    )
    assert rejected.status_code == 409 and rejected.json()["detail"] == "SITE_IMAGE_STORAGE_LIMIT"
    attached = control.post(
        SITE + "files", headers={**AUTH, "Idempotency-Key": "ordinary"},
        params={"name": "new.webp"}, content=data,
    )
    assert attached.status_code == 201
    select_photo(manual_draft, "asset_upload_" + attached.json()["fileId"])
    rejected = save(manual_draft)
    assert rejected.status_code == 409 and rejected.json()["detail"] == "SITE_IMAGE_STORAGE_LIMIT"
    assert save(original).status_code == 200
    select_photo(manual_draft, first)
    assert save(manual_draft).status_code == 200
    assert control.get(SITE + "editor-images/" + first, headers=AUTH).content == data
    with db() as conn:
        assert set(section_images.pinned(conn, "founder-a")) == {first}


def test_photo_visibility_and_restore(manual_draft, monkeypatch, tmp_path):
    from packages import section_images
    from packages.sitespec import spec_hash
    import files

    public = TestClient(runtime)
    draft = manual_draft
    original = deepcopy(draft)
    photo = upload_image()
    image_url = "/sites/founder-a/images/" + photo
    preview = control.get(SITE + "editor-images/" + photo, headers=AUTH)
    assert preview.headers["content-type"] == "image/webp"
    assert public.get(image_url).status_code == 404
    draft["spec"]["brandColor"] = "#2B1A66"
    draft["spec"]["blocks"][2]["background"] = "tint"
    select_photo(draft, photo)
    assert save(draft).json()["spec"] == draft["spec"]
    assert public.get(image_url).status_code == 404
    assert post("releases", draft).status_code == 202
    current = public.get("/sites/founder-a").json()
    assert current["spec"] == draft["spec"]
    assert public.get(image_url).content == preview.content
    assert public.get(image_url.replace("founder-a", "founder-b")).status_code == 404
    assert post("unpublish", {}).status_code == 200
    assert public.get(image_url).status_code == 404
    assert post("reopen", {}).status_code == 200
    assert public.get(image_url).content == preview.content

    # One editing slot. Release history retains the first photo without occupying
    # that slot once the owner removes it from the saved draft.
    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    monkeypatch.setattr(files, "KEEP", 1)
    original.update(revision=draft["revision"] + 1, baseRelease=current["releaseId"])
    assert save(original).status_code == 200
    next_photo = upload_image(key="next")
    assert public.get(image_url).content == preview.content
    second = dict(deepcopy(draft), baseRelease=current["releaseId"], revision=draft["revision"] + 1)
    second["spec"].pop("brandColor")
    second["spec"]["blocks"][2].pop("background")
    select_photo(second, next_photo)
    releases = SITE + "releases"
    second_key = {**AUTH, "Idempotency-Key": "second"}
    assert control.post(releases, headers=second_key, json=second).status_code == 202
    assert public.get("/sites/founder-a").json()["spec"] == second["spec"]
    assert public.get(image_url).status_code == 404

    restore = dict(targetGeneration=1, expectedGeneration=2, targetHash=spec_hash(draft["spec"]))
    key = {**AUTH, "Idempotency-Key": "restore"}
    path = tmp_path / "files" / "founder-a" / photo.removeprefix("asset_upload_")
    path.write_bytes(b"wrong")
    assert control.post(releases, headers=key, json=restore).status_code == 409
    assert public.get("/sites/founder-a").json()["spec"] == second["spec"]
    path.write_bytes(preview.content)
    assert control.post(releases, headers=key, json=restore).status_code == 202
    assert public.get("/sites/founder-a").json()["spec"] == draft["spec"]
    assert public.get(image_url).content == preview.content
    assert public.get(image_url.replace(photo, next_photo)).status_code == 404


def test_stock_choices_require_approval_and_respect_personal_slots(page, monkeypatch):
    import sys
    from types import SimpleNamespace
    import packages
    from packages import section_images

    asset = "asset_stock_sample"
    checked = []
    receipt = SimpleNamespace(require_available=checked.append)
    monkeypatch.setitem(sys.modules, "packages.stock_photos", receipt)
    monkeypatch.setattr(packages, "stock_photos", receipt, raising=False)
    monkeypatch.setattr(section_images, "_stock", lambda: {asset: ("Sample", False)})
    new = deepcopy(page)
    select_photo({"spec": new}, asset)
    assert section_images.editable(None, "founder-a", page, new)
    assert checked == [asset]
    for target in (page, new):
        target["blocks"][2]["type"] = "CaseCards"
    assert not section_images.editable(None, "founder-a", page, new)
    for target in (page, new):
        target["blocks"][2]["type"] = "CategoryCards"
        target["blocks"][1]["props"]["backgroundImage"] = "asset_original"
    new["blocks"][1]["props"]["backgroundImage"] = asset
    assert not section_images.editable(None, "founder-a", page, new)


def test_static_build_only_stages_selected_images(manual_draft, monkeypatch, tmp_path):
    from packages import publish_assets as assets

    root = tmp_path / "public"
    for name in ("_next/static/page.js", "sections/site.css", "sections/page.js", "sections/page-parts.js", "sections/start.js",
                 "sections/lengths.js", "sections/review/render.js", "sections/photos/upload_leaked.webp"):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b'fetch("/__published.json")')
    (root / "index.html").write_text('<html><body><script src="/_next/static/page.js"></script></body></html>')
    upload_image(key="private")
    asset = upload_image()
    select_photo(manual_draft, asset)
    assert save(manual_draft).status_code == 200
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "isolated")
    monkeypatch.setattr(assets, "_aws", lambda: ({"Bucket": "fake", "PhotoLayout": "site-set-v1"}, None, None))
    stored = {}
    monkeypatch.setattr(assets, "_verify_or_upload", lambda s3, bucket, key, data: stored.update({key: data}))
    build, photos = assets._stage(root, [manual_draft["spec"]], "founder-a")
    images = {k: v for k, v in stored.items() if k.endswith(".webp")}
    assert f"build/{build}/index.html" in stored
    assert list(images) == [f"public/{assets._owner('founder-a')}/photos/{photos}/{asset[6:]}.webp"]
    assert next(iter(images.values())) == control.get(SITE + "editor-images/" + asset, headers=AUTH).content
    select_photo(manual_draft, "asset_stock_missing")
    with pytest.raises(assets.PublishError, match="stock_missing.webp"):
        assets._files(root, [manual_draft["spec"]])


@pytest.fixture
def reply(monkeypatch):
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    data = {}

    def ask(rules, message, check, stopped, kind, tokens=4096, files=()):
        assert tokens > 4096
        data.update(message=message, files=files)
        content = [{"text": json.dumps(data["answer"])}]
        raw = {"stopReason": "end_turn", "output": {"message": {"content": content}}}
        return check(json.dumps(raw).encode())

    monkeypatch.setattr(provider, "ask", ask)
    monkeypatch.setattr(
        "workers.ai.sections.photos.find",
        lambda _: {
            "asset_hero-bg": "배경",
            "asset_avatar": "강사",
            "asset_banner-art": "배너",
        },
    )
    example = json.loads(
        (COMPONENTS / "examples/site-weekend-data.json").read_text("utf8")
    )
    header, hero, _, about, category, classes, _, banner, footer = example["sections"]
    data["about"] = about
    data["menu"] = header["props"]["menu"][:3]
    header["props"]["menu"] = data["menu"][1:]
    data["blocks"] = [header, hero, category, classes, banner, footer]
    return data


@components
@pytest.mark.parametrize("notices", [[], [{"id": "photo", "title": "사진 확인", "detail": "선택한 사진을 확인해 주세요.", "required": True}], [{"id": "broken"}]])
def test_generate(reply, monkeypatch, notices):
    from workers.ai.sections.generate import generate, to_page, to_spec

    sections = [
        {"type": b["type"], "variant": b["variant"], "props": b["props"]}
        for b in reply["blocks"]
    ]
    plan = [
        {"type": s["type"], "variant": s["variant"], "required": True} for s in sections
    ]
    monkeypatch.setattr("workers.ai.sections.compose.draw", lambda *_: plan)
    reply["answer"] = {"theme": "clean-blue", "sections": sections, "notes": notices}
    prompt = json.dumps(sections, ensure_ascii=False)
    result = generate(prompt)
    expected = notices if notices and "required" in notices[0] else []
    assert result.get("notes", []) == expected
    spec = result["spec"]
    assert "notes" not in spec
    assert all(spec[key] for key in ("theme", "fill", "space"))
    PAGE.validate_python(spec)
    page = to_page(spec)
    assert (page["fill"], page["space"]) == (spec["fill"], spec["space"])
    assert to_spec(page) == spec
    blocks = spec["blocks"]
    assert [(b["type"], b["variant"]) for b in blocks] == [
        (s["type"], s["variant"]) for s in sections
    ]
    message = reply["message"].split("<요청>")[0]
    for s in sections:
        _, found, message = message.partition(f"{s['type']}({s['variant']})")
        assert found
    # 인사나 질문이면 페이지로 만들지 않는다(#93).
    page = reply["answer"]
    reply["answer"] = {"pageType": "none", "notes": []}
    with pytest.raises(NotPageRequest):
        generate("안녕")
    reply["answer"] = page
    for bad in (
        sections[:2] + sections[3:],
        sections[:2] + sections[2:4][::-1] + sections[4:],
    ):
        reply["answer"]["sections"] = bad
        with pytest.raises(ValueError):
            generate(prompt)
    for key, value in (
        ("description", "98765원"),
        ("backgroundImage", "asset_unknown"),
    ):
        reply["answer"]["sections"] = deepcopy(sections)
        reply["answer"]["sections"][1]["props"][key] = value
        with pytest.raises(ValueError):
            generate(prompt)
    # A number written only in an attached text is known, one from nowhere is not.
    reply["answer"]["sections"] = deepcopy(sections)
    reply["answer"]["sections"][1]["props"]["description"] = "98765원"
    files = [("notes.txt", "수강료 98,765원"), ("photo.jpg", b"webp")]
    assert generate(prompt, files=files)["spec"]["blocks"][1]["props"]["description"] == "98765원"
    assert reply["files"] == files


def _saved_sections(name):
    from workers.ai.sections.generate import to_spec

    return to_spec(json.loads((COMPONENTS / "examples" / f"site-{name}.json").read_text("utf8")))


@components
@pytest.mark.parametrize(("name", "kind", "destination"), [
    ("screen-hero", "ToolCards", "ClassCards"),
    ("center-hero", "ServiceTiles", "ServiceRows"),
])
def test_edit_saved_sections_cleans_removed_target(reply, name, kind, destination):
    from workers.ai.sections import parts
    from workers.ai.sections.edit import apply, edit
    from workers.ai.sections.generate import to_page, to_spec

    page = _saved_sections(name)
    current = kind in parts.catalog()["$defs"]
    if not current:
        # No private retired examples on the new pin. Exercise the same cleanup
        # on a minimal saved block without asking the provider to author it.
        props = ({"cards": [{"visual": {"kind": "color"}} for _ in range(3)]}
                 if kind == "ToolCards" else {"tiles": [{"target": "none"} for _ in range(2)]})
        page["blocks"] = [
            dict(type=kind, id="old", variant="basic", props=props),
            dict(type=destination, id="gone", variant="basic", props={}),
        ]
    by_type = {block["type"]: block for block in page["blocks"]}
    source = by_type[kind]
    if kind == "ToolCards":
        cards = source["props"]["cards"]
        cards[0]["button"] = {"label": "보기", "target": destination}
        cards[0]["visual"] = {"kind": "color"}
        for card in cards[1:]:
            card["button"] = {"label": "신청", "target": "open-apply"}
    else:
        tiles = source["props"]["tiles"]
        tiles[0].update(target=destination, mark={"kind": "none"})
        tiles[1]["mark"] = {"kind": "icon", "icon": "check_circle"}
    original = deepcopy(page)
    reply["answer"] = {"changes": [{"op": "remove", "id": by_type[destination]["id"]}]}
    if current:
        changed = edit(page, "연결된 목록을 삭제해줘")["spec"]
    else:
        changed = to_spec(apply(to_page(page), reply["answer"]["changes"]))
    assert page == original
    assert destination not in {block["type"] for block in changed["blocks"]}
    kept = next(block for block in changed["blocks"] if block["id"] == source["id"])
    assert kept["type"] == kind
    if kind == "ToolCards":
        cards = kept["props"]["cards"]
        assert "button" not in cards[0] and cards[0]["visual"] == {"kind": "graphic", "graphic": "practice"}
        assert cards[1]["button"]["target"] == "open-apply" and "button" not in cards[2]
    else:
        tiles = kept["props"]["tiles"]
        assert tiles[0]["target"] == "none" and all(tile["mark"] == {"kind": "none"} for tile in tiles)


@components
@pytest.mark.parametrize("invented", ["최고", "3개월"])
def test_edit_saved_overview_requires_original_fact(reply, invented):
    from workers.ai.sections.edit import edit

    from workers.ai.sections import parts

    page = _saved_sections("steps")
    if "OverviewBand" not in parts.catalog()["$defs"]:
        assert all(s["type"] != "OverviewBand" for s in page["blocks"])
        section = {"type": "OverviewBand", "props": {"stats": [{"value": invented}]}}
        issues = parts.errors({"sections": [section]}, "3회")
        assert len(issues) == 1 and "OverviewBand: 운영자가 준 글" in issues[0]
        assert not parts.errors({"sections": [section]}, invented)
        return
    overview = next(block for block in page["blocks"] if block["type"] == "OverviewBand")
    overview["props"]["stats"][0]["value"] = "3회"
    revised = deepcopy(overview)
    ident = revised.pop("id")
    revised["props"]["stats"][0]["value"] = invented
    reply["answer"] = {"changes": [{"op": "replace", "id": ident, "section": revised}]}
    with pytest.raises(ValueError, match="OverviewBand: 운영자가 준 글"):
        edit(page, "요약 수정해줘")
    revised["props"]["stats"][0]["value"] = "공식"
    changed = edit(page, "요약 수정해줘", prompt="공식")["spec"]
    saved = next(block for block in changed["blocks"] if block["id"] == ident)
    assert saved["props"]["stats"][0]["value"] == "공식"


@components
@pytest.mark.parametrize(("name", "kind"), [
    ("screen-hero", "ToolCards"), ("center-hero", "ServiceTiles"), ("steps", "OverviewBand"),
])
def test_retired_section_is_existing_only(name, kind):
    from workers.ai.sections import parts
    from workers.ai.sections.edit import apply, change_schema, usable
    from workers.ai.sections.generate import to_page

    page = to_page(_saved_sections(name))
    available = kind in parts.catalog()["$defs"]
    if available:
        legacy = deepcopy(next(block for block in page["sections"] if block["type"] == kind))
        ident = legacy.pop("id")
    else:
        assert not parts.LEGACY_SECTIONS.intersection(s["type"] for s in page["sections"])
        legacy = dict(type=kind, variant="basic", props={})
        with pytest.raises(ValueError, match="먼저 변환"):
            usable({"sections": [*page["sections"], dict(legacy, id="old")]}, "수정")
    other = page["sections"][0]["id"]
    assert kind not in parts.MENU and kind not in parts.RULES and parts.menu_label(kind)
    choices = usable(page, "섹션 하나 추가")
    assert (kind in choices) == available
    schema = change_schema(choices, {}, set(choices), [s["id"] for s in page["sections"]])
    changes = schema["properties"]["changes"]["items"]["anyOf"]
    add = next(item["properties"]["section"] for item in changes if item["properties"]["op"]["const"] == "add")
    if "$ref" in add:
        assert add["$ref"] == "#/$defs/Section"
        add = schema["$defs"]["Section"]
    assert add["anyOf"] and all(item["$ref"].rsplit("/", 1)[-1] not in parts.LEGACY_SECTIONS for item in add["anyOf"])
    assert not parts.LEGACY_SECTIONS.intersection(usable(to_page(_saved_sections("weekend-data")), "섹션 추가"))
    for change in ({"op": "add", "after": other}, {"op": "replace", "id": other}):
        with pytest.raises(ValueError, match="기존 자리"):
            apply(page, [dict(change, section=legacy)])
    if available:
        result = apply(page, [{"op": "replace", "id": ident, "section": legacy}])
        assert any(s["id"] == ident and s["type"] == kind for s in result["sections"])
    else:
        assert not parts.LEGACY_SECTIONS.intersection(schema["$defs"])


@components
def test_edit(reply):
    from workers.ai.sections.edit import edit

    blocks = reply["blocks"]
    page = {
        "schemaVersion": 2,
        "pageType": "landing",
        "siteName": "주말데이터",
        "theme": "clean-blue",
        "blocks": blocks,
    }
    header, hero, category, classes, banner, footer = blocks

    def run(*changes, reason=None, source=page, files=()):
        reply["answer"] = {"changes": changes, "reason": reason}
        return edit(deepcopy(source), "수업 수정", files=files)

    section = deepcopy(banner)
    ident = section.pop("id")
    section["props"]["title"] = "새 수업"
    changed = run({"op": "replace", "id": ident, "section": section})
    assert changed["spec"] == dict(
        page, blocks=blocks[:4] + [dict(section, id=ident), footer]
    )
    moved = run({"op": "move", "id": classes["id"], "after": hero["id"]})
    assert moved["spec"] == dict(
        page, blocks=[header, hero, classes, category, banner, footer]
    )
    branded = run({"op": "setBrand", "brandColor": "#123ABC"})
    assert branded["spec"] == dict(page, brandColor="#123ABC")
    styled = dict(page, fill="gradient", space="narrow")
    changed = run({"op": "setBrand", "fill": "solid", "space": "wide"}, source=styled)
    assert changed["spec"] == dict(page, fill="solid", space="wide")
    branded = run({"op": "setBrand", "brandColor": "#123ABC"}, source=styled)
    assert branded["spec"] == dict(styled, brandColor="#123ABC")
    full = deepcopy(page)
    full["blocks"].insert(2, reply["about"])
    full["blocks"][0]["props"]["menu"] = reply["menu"]
    removed = run({"op": "remove", "id": reply["about"]["id"]}, source=full)
    assert removed["spec"] == page
    source = dict(page, blocks=blocks[:4] + [footer])
    added = run(
        {"op": "add", "after": classes["id"], "section": section}, source=source
    )
    new = added["spec"]["blocks"][4]["id"]
    assert new not in {b["id"] for b in source["blocks"]}
    assert added["spec"] == dict(
        page, blocks=blocks[:4] + [dict(section, id=new), footer]
    )
    section["props"]["title"] = "모집 98765명"
    priced = {"op": "replace", "id": ident, "section": section}
    with pytest.raises(ValueError):
        run(priced)
    files = [("notes.txt", "모집 98765명")]
    assert run(priced, files=files)["spec"]["blocks"][4]["props"] == section["props"]
    assert reply["files"] == files
    with pytest.raises(ValueError):
        run({"op": "remove", "id": "unknown"})
    with pytest.raises(ValueError):
        run()
    assert run(reason="불가능") == {"spec": page, "reason": "불가능"}


@components
def test_edit_picked_parts(draft):
    """고른 부분은 섹션이 달라도 함께 보내고, 그 글만 바뀐다."""
    blocks = draft["spec"]["blocks"]
    block = next(b for b in blocks if isinstance(b["props"].get("cards"), list) and "title" in b["props"]["cards"][0])
    path = "generations/" + draft["jobId"] + "/edits"
    body = {"revision": draft["revision"], "spec": draft["spec"], "request": "새 글"}
    for bad in ([], ["el_999/title"], ["title"], ["el_001/<b>"]):
        assert post(path, dict(body, parts=bad)).status_code == 422
    parts = [f"{block['id']}/cards.0.title", f"{blocks[1]['id']}/"]
    spec = read(post(path, dict(body, parts=parts)))["spec"]
    block["props"]["cards"][0]["title"] = "새 글"
    assert spec == draft["spec"]


@components
def test_picked_parts_prompt(reply, monkeypatch):
    from workers.ai.sections.edit import picked_parts

    page = {"sections": reply["blocks"]}
    banner = reply["blocks"][4]
    text = picked_parts(page, [banner["id"] + "/title", banner["id"] + "/@site-icon.0", banner["id"] + "/"])
    assert json.dumps(banner["props"]["title"], ensure_ascii=False) in text
    assert "꾸밈 @site-icon.0" in text and "섹션 전체" in text


@components
def test_edit_keeps_hidden_parts(reply):
    """AI가 글만 고치면 뺀 부분은 그대로 빠져 있고, 모양을 바꾸면 이어 쓰지 않는다."""
    from workers.ai.sections.edit import edit, keep_hidden

    page = {
        "schemaVersion": 2,
        "pageType": "landing",
        "siteName": "주말데이터",
        "theme": "clean-blue",
        "blocks": deepcopy(reply["blocks"]),
    }
    banner, classes = page["blocks"][4], page["blocks"][3]
    banner["hidden"], classes["hidden"] = ["title"], ["cards.0"]
    banner["background"] = classes["background"] = "tint"

    def run(section):
        change = {"op": "replace", "id": banner["id"], "section": section}
        reply["answer"] = {"changes": [change], "reason": None}
        return edit(deepcopy(page), "수업 수정")["spec"]["blocks"]

    section = {k: deepcopy(banner[k]) for k in ("type", "variant", "props")}
    section["props"]["title"] = "새 수업"
    after = run(section)
    assert after[4]["hidden"] == ["title"]
    assert after[3]["hidden"] == ["cards.0"]
    assert after[4]["background"] == after[3]["background"] == "tint"
    changed = deepcopy(page)
    del changed["blocks"][4]["hidden"], changed["blocks"][3]["hidden"]
    changed["blocks"][4]["variant"] = "other"
    changed["blocks"][3]["props"]["cards"].pop()
    kept, lost = keep_hidden(page, changed)
    assert not any("hidden" in b for b in kept["blocks"][4:])
    assert lost


@components
def test_hidden_cards_follow_ai_edits():
    """AI가 카드를 옮기거나 지워도 다른 카드를 빼지 않는다. 알 수 없으면 다시 보이고 개수를 알린다."""
    from workers.ai.sections.edit import keep_hidden

    def run(cards, *hidden):
        block = {"id": "el_1", "type": "Cards", "variant": "basic"}
        old = {"blocks": [{**block, "props": {"cards": [{"title": t} for t in "가나다"]}, "hidden": list(hidden)}]}
        new = {"blocks": [{**block, "props": {"cards": [{"title": t} for t in cards]}}]}
        kept, lost = keep_hidden(old, new)
        return kept["blocks"][0].get("hidden"), len(lost)

    assert run("가나다", "cards.0", "cards.1.title") == (["cards.0", "cards.1.title"], 0)
    assert run("다나가", "cards.0", "cards.0@site-icon.0") == (["cards.2", "cards.2@site-icon.0"], 0)
    assert run("나다", "cards.0", "cards.2") == (["cards.1"], 0)
    assert run("라나다", "cards.0") == (["cards.0"], 0)
    assert run("나라다", "cards.0") == (None, 1)
    assert run("가나다라", "cards.0") == (["cards.0"], 0)


@components
def test_hidden_card_stays_hidden_when_moved_or_copied():
    """뺀 카드를 고쳐서 옮기거나 복제해도 그 내용은 방문자에게 가지 않는다. 짝을 모르면 알린다."""
    from packages.hidden import public_spec
    from workers.ai.sections.edit import keep_hidden

    def card(title, description):
        return {"title": title, "description": description, "icon": "star"}

    a, b, c = card("가", "비공개 가격 731원"), card("나", "둘째 설명"), card("다", "셋째 설명")
    secret = a["description"]

    def run(cards, *hidden, old=(a, b, c)):
        block = {"id": "el_1", "type": "Cards", "variant": "basic"}
        before = {"blocks": [{**block, "props": {"cards": deepcopy(list(old))}, "hidden": list(hidden)}]}
        kept, lost = keep_hidden(before, {"blocks": [{**block, "props": {"cards": deepcopy(cards)}}]})
        assert lost or secret not in json.dumps(public_spec(kept), ensure_ascii=False)
        return kept["blocks"][0].get("hidden"), len(lost)

    a2, b2 = {**a, "title": "새 가"}, {**b, "title": "새 나"}
    assert run([b2, a2, c], "cards.0") == (["cards.1"], 0)
    assert run([b2, a2, c], "cards.0.description") == (["cards.1.description"], 0)
    assert run([a, a, c], "cards.0") == (["cards.0", "cards.1"], 0)
    assert run([a, a2, c], "cards.0") == (["cards.0", "cards.1"], 0)
    assert run([a, b, c, a], "cards.0.description") == (["cards.0.description", "cards.3.description"], 0)
    # 어느 카드였는지 알 값이 없으면 다시 보이고 알린다.
    assert run([card("라", "새 글"), card("마", "다른 글"), c], "cards.0") == (None, 1)
    # 뺀 카드와 아이콘만 같은 새 카드는 빼지 않는다.
    assert run([a, b, c, card("라", "새 글")], "cards.0") == (["cards.0"], 0)


@components
def test_hidden_words_are_not_reused():
    """뺀 글을 보이는 칸이나 새 섹션에 옮겨 쓰면 거절한다."""
    from workers.ai.sections.edit import finish

    secret = "비공개 가격 731원"
    block = {"id": "el_1", "type": "Cards", "variant": "basic", "props": {"title": "수업", "description": secret}, "hidden": ["description"]}
    old = {"blocks": [block, {"id": "el_2", "type": "Cards", "variant": "basic", "props": {"title": "안내"}}]}

    def run(change, request="고쳐줘"):
        new = deepcopy(old)
        del new["blocks"][0]["hidden"]
        change(new["blocks"])
        return finish(old, new, request=request)

    assert run(lambda b: b[1]["props"].update(title="새 안내"))["spec"]["blocks"][0]["hidden"] == ["description"]
    copied = {"id": "el_3", "type": "Cards", "variant": "basic", "props": {"description": secret}}
    for change in (
        lambda b: b[0]["props"].update(title=f"{secret} 안내"),
        lambda b: b[1]["props"].update(title="비공개  가격 731원"),
        lambda b: b.append(copied),
        lambda b: b.__setitem__(0, copied),
    ):
        with pytest.raises(ValueError, match="옮겨 쓰지"):
            run(change)
    # 요청에 직접 적은 글은 쓸 수 있다.
    assert run(lambda b: b[1]["props"].update(title=secret), f"제목을 {secret}으로")["reason"] is None
    # 모양을 바꿔 뺀 부분을 못 찾으면 막지 않고 알린다.
    assert "다시 보여요" in run(lambda b: b[0].update(variant="other"))["reason"]


@components
@pytest.mark.parametrize("sort", ["asset_upload_" + "a" * 32, "asset_stock_class__01"])
def test_hidden_photo_is_not_moved_to_a_visible_place(sort):
    """뺀 사진을 다른 카드나 섹션의 사진과 맞바꾸면 거절한다. 카드째 옮기면 뺀 채로 따라간다."""
    from packages.section_images import visible
    from workers.ai.sections.edit import finish

    def card(title, photo):
        return {"title": title, "description": title + " 소개", "visual": {"image": photo}}

    cards = [card("첫 수업", sort), card("둘째 수업", "asset_two")]
    old = {"blocks": [
        {"id": "el_1", "type": "ItemCards", "variant": "basic", "props": {"title": "수업", "cards": cards}, "hidden": ["cards.0.visual.image"]},
        {"id": "el_2", "type": "ContactBand", "variant": "basic", "props": {"title": "상담", "image": "asset_three"}},
    ]}

    def run(change, old=old):
        new = deepcopy(old)
        new["blocks"][0].pop("hidden", None)
        change(new["blocks"][0]["props"]["cards"], new["blocks"])
        return finish(old, new)

    def swap(c, b):
        c[0]["visual"], c[1]["visual"] = c[1]["visual"], c[0]["visual"]

    def swap_section(c, b):
        c[0]["visual"]["image"], b[1]["props"]["image"] = b[1]["props"]["image"], c[0]["visual"]["image"]

    def add(c, b):
        b.append({"id": "el_3", "type": "ContactBand", "variant": "basic", "props": {"title": "새로", "image": sort}})

    for change in (swap, swap_section, add):
        with pytest.raises(ValueError, match="사진을"):
            run(change)
    # 제목과 사진뿐인 카드는 어느 것이 옮겨졌는지 몰라 다시 보인다고 알린다.
    bare = deepcopy(old)
    for c in bare["blocks"][0]["props"]["cards"]:
        del c["description"]
    assert "다시 보여요" in run(swap, bare)["reason"]
    moved = run(lambda c, b: c.reverse())["spec"]
    assert moved["blocks"][0]["hidden"] == ["cards.1.visual.image"] and sort not in visible(moved)
    assert run(lambda c, b: c[1]["visual"].update(image="asset_new"))["reason"] is None
    # 다른 곳에 이미 보이던 사진은 뺀 사진이 아니다.
    both = deepcopy(old)
    both["blocks"][1]["props"]["image"] = sort
    run(lambda c, b: c[1]["visual"].update(image=sort), both)
    # 다른 부분이 다시 보인다고 알릴 때도 사진은 막는다.
    two = deepcopy(old)
    two["blocks"][1] |= {"hidden": ["title"]}

    def lose(c, b):
        b[1]["variant"] = "other"
        swap(c, b)

    with pytest.raises(ValueError, match="사진을"):
        run(lose, two)


@components
def test_ai_answer_cannot_show_a_hidden_photo(reply):
    """AI 답부터 저장할 결과까지 거쳐도 뺀 사진이 보이지 않고, AI에게 뺀 사진이라고 알린다."""
    from workers.ai.sections.edit import edit, to_spec
    from workers.ai.sections.parts import fill

    spec = to_spec(fill(json.loads((COMPONENTS / "examples/site-photo-set.json").read_text("utf8"))))
    spec |= {"pageType": "landing"}
    block = next(b for b in spec["blocks"] if b["type"] == "ItemCards")
    first, second = block["props"]["cards"][:2]
    photo = first["visual"]["image"]
    block["hidden"] = ["cards.0.visual.image"]
    section = {k: deepcopy(block[k]) for k in ("type", "variant", "props")}
    cards = section["props"]["cards"]
    cards[0]["visual"]["image"], cards[1]["visual"]["image"] = second["visual"]["image"], photo
    reply["answer"] = {"changes": [{"op": "replace", "id": block["id"], "section": section}], "reason": None}
    with pytest.raises(ValueError, match="사진을"):
        edit(deepcopy(spec), "두 번째 카드 사진을 바꿔줘")
    assert f"{photo} (창업자가 뺀 사진" in reply["message"]


@components
def test_copied_section_does_not_show_short_hidden_words():
    """뺀 가격처럼 짧은 글도, 든 카드나 섹션을 통째로 복제하면 거절한다."""
    from workers.ai.sections.edit import finish

    cards = [{"title": "가", "price": "731원"}, {"title": "나", "price": "900원"}]
    block = {"id": "el_1", "type": "Cards", "variant": "basic", "props": {"title": "수업", "cards": cards}}

    def run(props, *hidden):
        old = {"blocks": [{**block, "hidden": list(hidden)}]}
        return finish(old, {"blocks": [deepcopy(block), {**block, "id": "el_2", "props": props}]})

    for hidden in ("cards.0", "cards.0.price", "title"):
        with pytest.raises(ValueError, match="글을"):
            run(deepcopy(block["props"]), hidden)
    # 짧은 말이 우연히 같은 다른 카드는 막지 않는다.
    assert run({"title": "새 수업", "cards": [{"title": "다", "price": "731원"}]}, "cards.0")["reason"] is None


@components
def test_edit_does_not_leave_only_hidden_parts():
    from workers.ai.sections.edit import finish

    block = {"id": "el_1", "type": "Cards", "variant": "basic", "props": {"title": "수업", "description": "소개"}, "hidden": ["title"]}

    def run(props, before=block):
        new = {k: v for k, v in before.items() if k != "hidden"} | {"props": props}
        return finish({"blocks": [before]}, {"blocks": [new]})["spec"]["blocks"][0]

    for props in ({"title": "수업"}, {"title": "수업", "description": ""}):
        with pytest.raises(ValueError, match="비어요"):
            run(props)
    assert run({"title": "수업", "image": "asset_photo"})["hidden"] == ["title"]
    # 전부터 보이는 글이 없던 섹션은 막지 않는다.
    only = {**block, "props": {"title": "수업"}}
    assert run({"title": "수업 안내"}, only)["hidden"] == ["title"]


@components
def test_title_request_with_describing_words_stays_in_scope():
    """제목만 고르고 "이 제목을 짧게 바꿔줘"라고 해도 다른 카드의 제목은 바꾸지 못한다."""
    from workers.ai.sections.edit import check_scope

    page = {"sections": [{"id": "el_1", "type": "Cards", "variant": "basic", "props": {"cards": [{"title": t, "description": "글"} for t in "가나"]}}]}

    def run(request, **titles):
        new = deepcopy(page)
        for at, title in titles.items():
            new["sections"][0]["props"]["cards"][int(at[1:])]["title"] = title
        check_scope(page, new, request, None, None, [], ["el_1/cards.0.title"])

    for request in ("제목 바꿔줘", "이 제목을 짧게 바꿔줘", "고른 제목을 조금 더 쉽게 고쳐 주세요.", "이 제목 줄여줘"):
        run(request, _0="새 제목")
        with pytest.raises(ValueError, match="고른 부분"):
            run(request, _0="새 제목", _1="다른 제목")
    for request in ("모든 제목을 짧게 바꿔줘", "이 제목과 다른 카드 제목을 짧게 바꿔줘"):
        run(request, _0="새 제목", _1="다른 제목")


@components
def test_title_request_changes_picked_title(reply):
    """고른 카드 제목만 바꾸면 통과하고, 고르지 않은 제목을 바꾸면 거절한다."""
    from workers.ai.sections.edit import edit

    page = {"schemaVersion": 2, "pageType": "landing", "siteName": "주말데이터", "theme": "clean-blue", "blocks": reply["blocks"]}
    cards = reply["blocks"][3]
    path = next(f"cards.0.{k}" for k in ("title", "name") if k in cards["props"]["cards"][0])

    def run(change):
        section = {k: deepcopy(cards[k]) for k in ("type", "variant", "props")}
        change(section["props"])
        reply["answer"] = {"changes": [{"op": "replace", "id": cards["id"], "section": section}], "reason": None}
        return edit(deepcopy(page), "제목 바꿔줘", selected=cards["id"], prompt="새 카드 제목, 다른 카드 제목", picked=[f"{cards['id']}/{path}"])["spec"]["blocks"][3]

    key = path.rpartition(".")[2]
    assert run(lambda p: p["cards"][0].update({key: "새 카드 제목"}))["props"]["cards"][0][key] == "새 카드 제목"
    with pytest.raises(ValueError, match="고른 부분"):
        run(lambda p: p["cards"][1].update({key: "다른 카드 제목"}))


@components
def test_title_request_with_other_parts_picked(reply):
    """설명이나 꾸밈만 고르고 제목을 바꾸라고 하면 그 카드와 섹션의 제목만 바꿀 수 있다."""
    from workers.ai.sections.edit import check_scope

    cards = reply["blocks"][3]
    page = {"sections": deepcopy(reply["blocks"])}
    page["sections"][3]["props"].setdefault("title", "수업")
    key = next(k for k in ("title", "name") if k in cards["props"]["cards"][0])

    def run(change, *picked):
        new = deepcopy(page)
        change(new["sections"][3]["props"])
        check_scope(page, new, "제목 바꿔줘", None, None, [], [f"{cards['id']}/{p}" for p in picked])

    for picked in ("cards.0.description", "cards.0@site-icon.0"):
        run(lambda p: p["cards"][0].update({key: "새 제목"}), picked)
        run(lambda p: p.update(title="새 제목"), picked)
        with pytest.raises(ValueError, match="고른 부분"):
            run(lambda p: p["cards"][1].update({key: "새 제목"}), picked)


@components
@pytest.mark.parametrize("picked", [["el_001/title"], ["el_001/description"], []])
def test_title_request_may_drop_its_accent(picked):
    """새 제목에 없는 강조 문구만 제목과 함께 바뀔 수 있다. 다른 자리와 아직 쓰는 강조 문구는 그대로 둔다."""
    from workers.ai.sections import edit

    props = {"title": "매일 줄여 봐요", "accent": "줄여", "description": "소개"}
    page = {"sections": [{"id": f"el_00{i}", "type": "HeroStats", "variant": "stats", "props": dict(props)} for i in (1, 2)]}

    def run(at=0, **change):
        new = deepcopy(page)
        new["sections"][at]["props"].update(change)
        edit.check_scope(page, new, "제목만 바꿔줘", None if picked else "el_001", None, [], picked)

    run(title="새로운 시작", accent="")
    run(title="새로운 시작", accent="시작")
    run(title="조금씩 줄여 봐요")
    for wrong in (
        {"accent": ""},  # 제목은 그대로
        {"title": "조금씩 줄여 봐요", "accent": ""},  # 아직 제목에 있는 말
        {"title": "새로운 시작", "accent": "없는 말"},
        {"title": "새로운 시작", "accent": "", "description": "다른 소개"},
        {"at": 1, "title": "새로운 시작", "accent": ""},  # 고르지 않은 섹션
    ):
        with pytest.raises(ValueError, match="바꾸세요"):
            run(**wrong)


@components
def test_title_request_stays_inside_any_title_shape():
    """두 줄 제목, 제목 묶음, 조각 제목도 제목만 바꾼다. 제목이 없으면 고른 부분 밖을 바꾸지 않는다."""
    from workers.ai.sections.edit import check_scope

    two = {"line1": "감 대신", "line2": "데이터로"}
    new_two = {"line1": "느낌 말고", "line2": "숫자로"}
    props = {
        "hero": {"title": two, "description": "소개"},
        "cards": {"heading": {"title": dict(two)}, "cards": [{"title": "가", "description": "나"}]},
        "about": {"segments": [{"text": "공방 "}, {"text": "소개"}], "eyebrow": "안내"},
        "links": {"links": [{"label": "가", "note": "나"}, {"label": "다", "note": "라"}]},
    }
    kinds = {"hero": "HeroFull", "cards": "FeatureCards", "about": "AboutSection", "links": "QuickLinks"}
    page = {"siteName": "공방", "sections": [{"id": i, "type": kinds[i], "variant": "basic", "props": p} for i, p in props.items()]}

    def run(picked, selected=None, site=None, **changes):
        new = deepcopy(page)
        new["siteName"] = site or new["siteName"]
        for section in new["sections"]:
            section["props"].update(changes.get(section["id"], {}))
        check_scope(page, new, "제목 바꿔줘", selected, None, [], picked)

    heading = {"heading": {"title": new_two}}
    segments = {"segments": [{"text": "새 공방"}]}
    first = {"links": [{"label": "새 이름", "note": "나"}, props["links"]["links"][1]]}
    for picked, selected, change in (
        (["hero/description"], None, {"hero": {"title": new_two}}),
        (["hero/@site-hero-screen__title.0"], None, {"hero": {"title": new_two}}),
        (["hero/title.line1"], None, {"hero": {"title": {**two, "line1": "느낌 말고"}}}),
        ([], None, {"hero": {"title": new_two}}),
        (["cards/cards.0.description"], None, {"cards": heading}),
        ([], "cards", {"cards": heading}),
        (["about/eyebrow"], None, {"about": segments}),
        ([], "about", {"about": segments}),
        (["links/links.0.label"], None, {"links": first}),
        (["links/links.0@site-icon.0"], None, {"links": first}),
        ([], "links", {"links": first}),
    ):
        run(picked, selected, **change)
        ident = next(iter(change))
        other = {"hero": {"description": "다른 소개"}} if ident != "hero" else {"about": {"eyebrow": "다른 안내"}}
        for wrong in ({**change, **other}, {**change, "site": "다른 이름"}):
            with pytest.raises(ValueError, match="바꾸세요"):
                run(picked, selected, **wrong)
    second = {"links": [props["links"]["links"][0], {"label": "새 이름", "note": "라"}]}
    for picked, change in (
        (["hero/description"], {"hero": {"title": new_two, "description": "다른 소개"}}),
        (["hero/title.line1"], {"hero": {"title": new_two}}),
        (["cards/cards.0.description"], {"cards": {"cards": [{"title": "가", "description": "다른 글"}]}}),
        (["links/links.0.label"], {"links": second}),
        (["links/links.0@site-icon.0"], {"links": second}),
    ):
        with pytest.raises(ValueError, match="고른 부분"):
            run(picked, **change)


@components
def test_new_title_without_accent_is_saved(reply):
    """AI가 강조 문구를 그대로 보내도 서버가 비우고, 제목만 바꾼 것으로 받아들인다."""
    from workers.ai.sections.edit import edit, to_spec
    from workers.ai.sections.parts import fill

    made = json.loads((COMPONENTS / "examples/site-stats-hero.json").read_text("utf8"))
    spec = to_spec(fill(made))
    hero = next(b for b in spec["blocks"] if b["type"] == "HeroStats")
    assert hero["props"]["accent"]
    section = {k: deepcopy(hero[k]) for k in ("type", "variant", "props")}
    section["props"]["title"] = "새로운 시작"
    reply["answer"] = {"changes": [{"op": "replace", "id": hero["id"], "section": section}], "reason": None}
    out = edit(deepcopy(spec), "제목만 바꿔줘", selected=hero["id"], picked=[f"{hero['id']}/title"])["spec"]
    props = next(b for b in out["blocks"] if b["id"] == hero["id"])["props"]
    assert props == {**hero["props"], "title": "새로운 시작", "accent": ""}


@components
def test_edit_of_hidden_part_says_so(reply, monkeypatch):
    """뺀 부분을 AI에게 알리고, 그 부분만 바뀌어 화면이 그대로면 안내한다."""
    from workers.ai import provider
    from workers.ai.sections.edit import edit

    page = {"schemaVersion": 2, "pageType": "landing", "siteName": "주말데이터", "theme": "clean-blue", "blocks": deepcopy(reply["blocks"])}
    banner = page["blocks"][4]
    banner["hidden"] = ["title"]
    sent, ask = [], provider.ask
    monkeypatch.setattr(provider, "ask", lambda rules, message, *a, **k: sent.append(message) or ask(rules, message, *a, **k))

    def run(**change):
        section = {k: deepcopy(banner[k]) for k in ("type", "variant", "props")}
        section["props"].update(change)
        reply["answer"] = {"changes": [{"op": "replace", "id": banner["id"], "section": section}], "reason": None}
        return edit(deepcopy(page), "수업 수정")["reason"]

    note = "뺀 부분이라 화면에는 보이지 않아요."
    assert run(title="새 수업") == note
    assert f"<뺀부분>\n- {banner['id']}(" in sent[0]
    text = next(k for k, v in banner["props"].items() if k != "title" and isinstance(v, str) and " " in v)
    assert run(title="새 수업", **{text: "수업 안내"}) is None
    del banner["hidden"]
    assert run(title="새 수업") is None
    assert "<뺀부분>" not in sent[-1]


@components
def test_public_page_masks_hidden_words(draft):
    """뺀 글은 초안에만 남고 방문자가 읽는 응답에는 없다."""
    hero = draft["spec"]["blocks"][1]
    words = hero["props"]["description"]
    hero["hidden"] = ["description"]
    assert save(draft).json()["spec"] == draft["spec"]
    assert post("releases", draft).status_code == 202
    seen = TestClient(runtime).get("/sites/founder-a").json()["spec"]["blocks"][1]
    assert words not in json.dumps(seen, ensure_ascii=False)
    assert seen["hidden"] == ["description"] and seen["props"]["title"] == hero["props"]["title"]
    assert control.get(SITE + "draft", headers=AUTH).json()["spec"] == draft["spec"]


def shown_to_visitors(props, *hidden, type="Cards"):
    from packages.hidden import public_spec

    return public_spec({"blocks": [{"id": "a", "type": type, "props": props, "hidden": list(hidden)}]})["blocks"][0]["props"]


def shape(text):
    return "".join("0" if c.isdigit() else "가" if c.isalpha() else c for c in text)


def test_public_spec_keeps_what_code_reads():
    card = {"title": "김하늘", "date": "2027.01.09", "phone": "010-1234-5678", "image": "asset_photo",
            "url": "https://example.org/me", "button": {"label": "신청", "target": "open-apply"}}
    props = {"cards": [card, deepcopy(card)]}
    first, second = shown_to_visitors(props, "cards.0", "cards.1.phone")["cards"]
    for got, old in ((first["title"], "김하늘"), (first["date"], card["date"]), (first["phone"], card["phone"]),
                     (first["button"]["label"], "신청"), (second["phone"], card["phone"])):
        assert got != old and shape(got) == shape(old)
    assert first["image"] == "asset_photo" and first["url"] == "https://example.com"
    assert first["button"]["target"] == "open-apply"
    assert second == {**card, "phone": second["phone"]}
    assert props["cards"][0] == card
    title = {"title": "매일 줄여 봐요", "accent": "줄여 봐요", "price": "9,000원"}
    for hidden, kept in (("accent", "매일 "), ("title", "")):
        seen = shown_to_visitors(title, hidden, "price")
        assert seen["accent"] != title["accent"] and seen["title"].endswith(seen["accent"])
        assert seen["title"].startswith(kept) and shape(seen["title"]) == shape(title["title"]) and seen["price"] == "9,000원"
    assert "매일" not in seen["title"]
    logos = {"items": [{"image": "asset_logo", "alt": "가온 회사"}, {"image": "asset_logo", "alt": "나래 회사"}]}
    first, second = shown_to_visitors(logos, "items.0.image")["items"]
    assert first["alt"] != "가온 회사" and second["alt"] == "나래 회사"


def test_masked_words_never_stay_the_same():
    for word in ("1", "11", "가", "가가"):
        assert shown_to_visitors({"title": word}, "title")["title"] != word


def test_masked_words_stay_apart():
    """화면은 글로 부분을 찾으므로 서로 다른 글이 같은 글로 바뀌면 뺀 부분을 찾지 못한다."""
    words = ["국어", "영어", "수학", "1월", "2월", "3", "4"]
    seen = shown_to_visitors({"cards": [{"title": w} for w in [*words, "국어"]]}, "cards")["cards"]
    got = [c["title"] for c in seen]
    assert len(set(got)) == len(words) and got[0] == got[-1]
    assert not any(a == b for a, b in zip(got[:5], words))


@pytest.mark.parametrize(("type", "key", "props"), [
    ("HeroScreen", "@site-hero-screen__title.0", {"title": {"line1": "<비밀>", "line2": "<비밀>둘"}}),
    ("FeatureCards", "@site-section-title.0", {"heading": {"title": {"line1": "<비밀>", "line2": "<비밀>둘"}}}),
    ("AboutSection", "@site-statement.0", {"segments": [{"text": "<비밀>"}, {"text": "<비밀>둘", "muted": True}]}),
    ("AboutSection", "@site-statement__muted.0", {"segments": [{"text": "그대로"}, {"text": "<비밀>", "muted": True}]}),
    ("AboutSection", "@site-stat__quote.0", {"stats": {"quote": {"quote": "<비밀>", "label": "그대로"}}}),
    ("AboutSection", "@div.0", {"stats": {"quote": {"quote": "<비밀>", "label": "그대로"}}}),
    ("FeaturedNews", "@time.0", {"main": {"date": "<비밀>"}, "items": [{"date": "그대로"}]}),
    ("FeaturedNews", "items.1@time.0", {"items": [{"date": "그대로"}, {"date": "<비밀>"}]}),
    ("ScheduleList", "items.0@site-schedule__date.0", {"items": [{"period": "<비밀>"}, {"period": "그대로"}]}),
    ("NoticeList", "items.0@site-notice__date.0", {"items": [{"date": "<비밀>"}, {"date": "그대로"}]}),
    ("PriceCards", "groups.0.items.0", {"groups": [{"label": "<비밀>", "items": [{"title": "<비밀>둘"}]},
                                                  {"label": "그대로", "items": [{"title": "그대로"}]}]}),
    ("QuoteBubbles", "title", {"title": "<비밀>", "stat": {"value": "<비밀>", "source": "그대로"}}),
])
def test_words_drawn_in_a_named_part_are_masked(type, key, props):
    """값이 아니라 그린 상자의 이름으로 뺀 부분도 그 안의 글을 가린다."""
    seen = json.dumps(shown_to_visitors(props, key, type=type), ensure_ascii=False)
    assert "비밀" not in seen
    assert seen.count("그대로") == json.dumps(props, ensure_ascii=False).count("그대로")


def test_hidden_upload_ids_are_replaced():
    a, b = ("asset_upload_" + c * 32 for c in "ab")
    props = {"image": a, "cards": [{"image": a}, {"image": b}, {"image": b, "photo": "asset_stock_x"}]}
    seen = shown_to_visitors(props, "cards.0.image", "cards.1", "cards.2.image", "cards.2.photo")
    # a는 다른 자리에 보이므로 그대로다. 같은 사진은 같은 ID로 바뀐다.
    assert seen["image"] == seen["cards"][0]["image"] == a
    assert b not in json.dumps(seen) and seen["cards"][1]["image"] == seen["cards"][2]["image"]
    assert re.fullmatch(r"asset_upload_[a-f0-9]{32}", seen["cards"][1]["image"])
    assert seen["cards"][2]["photo"] == "asset_stock_x"


def test_hidden_upload_is_not_served(manual_draft, monkeypatch, tmp_path):
    """뺀 사진의 원본은 공개 주소로 열리지 않고, 다시 넣으면 열린다."""
    from packages import stock_photos

    monkeypatch.setattr(stock_photos, "ROOT", tmp_path / "missing-approval")
    photo = upload_image()
    select_photo(manual_draft, photo)
    assert save(manual_draft).status_code == 200
    block = manual_draft["spec"]["blocks"][2]
    public = TestClient(runtime)
    for turn, (hidden, status) in enumerate(((["cards.0.image"], 404), ([], 200), (["cards.0"], 404))):
        block.pop("hidden", None)
        if hidden:
            block["hidden"] = hidden
        released = control.post(SITE + "releases", headers={**AUTH, "Idempotency-Key": f"release-{turn}"}, json=manual_draft)
        assert released.status_code == 202, released.text
        seen = public.get("/sites/founder-a")
        manual_draft.update(baseRelease=seen.json()["releaseId"], revision=manual_draft["revision"] + 1)
        assert (photo in seen.text) == (status == 200)
        assert public.get("/sites/founder-a/images/" + photo).status_code == status
        assert control.get(SITE + "editor-images/" + photo, headers=AUTH).status_code == 200


@components
def test_copy_edit_preserves_direct_choices(reply):
    from workers.ai.sections.edit import edit

    page = {"schemaVersion": 2, "pageType": "landing", "siteName": "주말데이터",
            "theme": "clean-blue", "brandColor": "#2468AC", "blocks": reply["blocks"]}
    banner = page["blocks"][4]
    replacement = deepcopy(banner)
    ident = replacement.pop("id")
    replacement["props"]["title"] = "새 소식"
    banner["background"] = "#ECE7FF"
    banner["props"]["image"] = "asset_upload_" + "a" * 32
    reply["answer"] = {"changes": [
        {"op": "setBrand", "brandColor": "#DEAD00"},
        {"op": "replace", "id": ident, "section": replacement},
    ]}
    edited = edit(page, "제목을 새 소식으로 바꿔줘")
    assert "대표 색은 유지" in edited["reason"]
    result = edited["spec"]
    assert result["brandColor"] == "#2468AC"
    assert result["blocks"][4] == {**banner, "props": {**banner["props"], "title": "새 소식"}}


@components
@pytest.mark.parametrize("prefix", [None, "일부 요청은 처리할 수 없어요."])
def test_copy_only_color_reply_explains_unchanged_page(reply, page, prefix):
    from workers.ai.sections.edit import edit

    page["blocks"] = reply["blocks"]
    page["brandColor"] = "#101820"
    reply["answer"] = {"changes": [{"op": "setBrand", "brandColor": "#9B3A18"}], "reason": prefix}
    edited = edit(page, "제목을 ‘오렌지’로 바꿔줘")
    assert edited["spec"] == page
    assert "대표 색은 유지" in edited["reason"] and "대표 색을 오렌지로" in edited["reason"]
    if prefix:
        assert prefix in edited["reason"]


@pytest.mark.parametrize("prefix", ["asset_upload_", "asset_stock_"])
@pytest.mark.parametrize("order", ["AC", "CAB", "AXBC"])
def test_photo_matches_card_after_delete_reorder_or_insert(prefix, order):
    from workers.ai.sections.appearance import retain_photos

    old = [{"title": key, "image": prefix + key.lower() * 32} for key in "ABC"]
    new = [{"title": key, "image": "asset_new"} for key in order]
    retain_photos(old, new, {item["image"] for item in old})
    assert [(card["title"], card["image"]) for card in new] == [
        (key, "asset_new" if key == "X" else prefix + key.lower() * 32) for key in order
    ]


def test_photo_protection_does_not_guess_people_or_restore_withheld_photos():
    from workers.ai.sections.appearance import retain_photos

    before = [
        {"id": "a", "name": "A", "avatar": "asset_stock_a"},
        {"id": "b", "name": "B", "avatar": "asset_stock_b"},
        {"name": "C", "avatar": "asset_stock_c"},
        {"name": "C", "avatar": "asset_stock_d"},
        {"name": "D", "avatar": "asset_stock_e"},
    ]
    after = [
        {"id": "a", "name": "X", "avatar": "asset_new"},
        {"id": "b", "name": "B", "avatar": "asset_new"},
        {"name": "C", "avatar": "asset_new"},
        {"name": "D", "avatar": "asset_new"},
        {"name": "D", "avatar": "asset_new"},
    ]
    approved = {card["avatar"] for card in before} - {"asset_stock_b"}
    assert retain_photos(before, deepcopy(after), approved) == after
    strip = ["asset_stock_c", "asset_stock_a"]
    assert retain_photos(strip[::-1], strip.copy(), approved, "images") == strip


@pytest.mark.parametrize("prompt", [
    "초록으로 바꿔줘", "전체 톤을 파랗게 해줘", "더 따뜻한 느낌으로", "한 단계 밝게 해줘",
    "첫 화면 배경을 바꿔줘", "그림 바꿔줘", "제목과 배경을 함께 바꿔줘", "제목을 고치고 사진도 바꿔줘",
    "두 번째 카드를 삭제해줘", "두 카드 순서를 바꿔줘", "문구와 색상을 바꿔줘",
    "문구는 그대로 두고 보라로 바꿔줘", "텍스트는 유지하고 바꿔줘", "제목 건드리지 말고 고쳐줘",
    "Keep the copy and use violet", "Make the title blue", "Make the title gold", "문구를 orange로",
    "제목을 오렌지로", "제목 골드로", "문구 연두로", "제목 카키로", "제목을 라벤더로",
    "제목과 테마를 바꿔줘", "제목을 더 진하게 해줘", "제목은 연하게", "제목과 배경을 화사하게",
])
def test_visual_request_can_change_appearance(prompt):
    from workers.ai.sections.appearance import copy_only

    assert not copy_only(prompt)


@pytest.mark.parametrize("prompt", ["제목을 새 소식으로 바꿔줘", "문구를 ‘그림 전시’로 변경",
                                    "제목을 ‘보라’로 바꿔줘", "제목을 ‘오렌지’로 바꿔줘", "오타 수정", "Fix the title"])
def test_copy_request_preserves_appearance(prompt):
    from workers.ai.sections.appearance import copy_only

    assert copy_only(prompt)


@components
@pytest.mark.parametrize(("prompt", "color"), [
    ("초록으로 바꿔줘", "#13623C"),
    ("전체 톤을 파랗게 해줘", "#204E9C"),
    ("더 따뜻한 느낌으로", "#9B3A18"),
    ("더 밝게 해줘", "#407154"),
    ("문구는 그대로 두고 보라로 바꿔줘", "#591180"),
    ("제목을 유지하고 분홍으로 바꿔줘", "#A01356"),
    ("문구를 핑크로 해줘", "#961549"),
    ("텍스트 주황으로 바꿔줘", "#9B3A18"),
    ("제목 검정으로 해줘", "#101010"),
    ("설명을 파랑으로 바꿔줘", "#204E9C"),
    ("제목 빨강으로 바꿔줘", "#9F1212"),
    ("문구를 노랑으로 바꿔줘", "#705800"),
    ("제목을 오렌지로 바꿔줘", "#9B3A18"),
    ("제목 골드로 바꿔줘", "#886300"),
    ("문구를 연두로 바꿔줘", "#497600"),
    ("제목을 카키로 바꿔줘", "#576236"),
    ("Make the title gold", "#886300"),
])
def test_brand_change_without_color_keyword(reply, page, prompt, color):
    from workers.ai.sections.edit import edit

    page["blocks"] = reply["blocks"]
    page["brandColor"] = "#101820"
    reply["answer"] = {"changes": [{"op": "setBrand", "brandColor": color}]}
    answer = edit(page, prompt)
    assert not answer["reason"]
    edited = answer["spec"]
    assert edited["brandColor"] == color and edited["blocks"] == page["blocks"]


@components
@pytest.mark.parametrize("prompt", ["첫 화면 배경을 바꿔줘", "그림 바꿔줘"])
def test_photo_change_without_photo_keyword(reply, page, prompt):
    from workers.ai.sections.edit import edit

    page["blocks"] = reply["blocks"]
    hero = page["blocks"][1]
    replacement = deepcopy(hero)
    ident = replacement.pop("id")
    hero["props"]["backgroundImage"] = "asset_upload_" + "b" * 32
    reply["answer"] = {"changes": [{"op": "replace", "id": ident, "section": replacement}]}
    assert edit(page, prompt)["spec"]["blocks"][1]["props"] == replacement["props"]


@components
def test_edit_scope(reply, page):
    from workers.ai.sections.edit import edit

    page["blocks"] = reply["blocks"]
    hero = deepcopy(page["blocks"][1])
    ident = hero.pop("id")
    hero["props"]["title"]["line1"] = "함께 배우는"
    title = {"op": "replace", "id": ident, "section": hero}
    style = {"op": "setBrand", "brandColor": "#123ABC", "font": "jua"}
    reply["answer"] = {"changes": [title]}
    result = edit(page, "제목을 바꿔줘")["spec"]
    assert result["blocks"][1] == dict(hero, id=ident)
    assert result["blocks"][2:] == page["blocks"][2:]
    with pytest.raises(ValueError, match="다른 모양"):
        edit(page, "Hero를 바꿔줘")
    extra = deepcopy(title)
    extra["section"]["props"]["description"] = "함께 시작해요."
    reply["answer"] = {"changes": [extra]}
    with pytest.raises(ValueError, match="title"):
        edit(page, "첫 화면 제목을 바꿔줘")
    reply["answer"] = {"changes": [style]}
    assert edit(page, "전체적인 분위기를 바꿔줘")["spec"] == dict(page, brandColor="#123ABC", font="jua")
    reply["answer"] = {"changes": [dict(style, tone="hapnida")]}
    assert edit(page, "분위기를 바꿔줘")["spec"] == dict(page, brandColor="#123ABC", font="jua", tone="hapnida")
    with pytest.raises(ValueError, match="디자인"):
        edit(page, "디자인을 바꿔줘")
    reason = "지원하지 않는 변경이에요."
    reply["answer"] = {"changes": [], "reason": reason}
    for request in ("제목을 바꿔줘", "디자인을 바꿔줘", "첫 화면 바꿔줘"):
        assert edit(page, request) == {"spec": page, "reason": reason}
    reply["answer"] = {"changes": [style, title]}
    for request in ("제목을 바꿔줘", "전체적인 분위기를 바꿔줘"):
        with pytest.raises(ValueError):
            edit(page, request)
    reply["answer"] = {"changes": [], "reason": "정확한 강좌명을 알려주세요."}
    with pytest.raises(ValueError, match="강좌명"):
        edit(page, "직장인을 위한 강의로 수정")


@components
@pytest.mark.parametrize("prompt", [
    "대표 색만 바꿔줘",
    "페이지 전체 색을 바꿔줘",
    "메인 색상을 파란색으로 바꿔줘",
    "메인 컬러 변경해줘",
    "첫 화면은 그대로 두고 대표 색만 바꿔줘",
])
def test_brand_preserves_hand_edited_footer(reply, page, prompt):
    from workers.ai.sections.edit import edit

    page["blocks"] = reply["blocks"]
    page["blocks"][-1]["props"]["copyright"] = "© 공방"
    reply["answer"] = {"changes": [{"op": "setBrand", "brandColor": "#123ABC"}]}
    page["form"] = {"title": "신청"}  # the model never sees it, and it stays
    result = edit(deepcopy(page), prompt)
    assert result["spec"] == dict(page, brandColor="#123ABC")


@components
@pytest.mark.parametrize("request_, pick", [("첫 화면을 다른 걸로 바꿔줘", False), ("이거 다른 섹션으로 바꿔줘", True)])
@pytest.mark.parametrize("kind, header", [("HeroFull", "SiteHeaderCta"), ("HeroStats", "SiteHeaderCta"), ("HeroScreen", "SiteHeaderPill")])
def test_edit_swaps_hero(reply, page, request_, pick, kind, header, monkeypatch):
    from workers.ai.sections.edit import edit
    monkeypatch.setattr("workers.ai.sections.photos.find", lambda _: {
        "asset_hero-bg": "제품 화면 캡처",
        "asset_banner-art": "배경",
    })

    page["blocks"] = reply["blocks"]
    old, button = page["blocks"][1], {"label": "자세히 보기", "action": "open-apply"}
    text = {"title": {"line1": "주말에 배우는", "line2": "데이터 수업"}, "description": "직접 해 봐요.", "primaryButton": button}
    props = {
        "HeroFull": {**text, "backgroundImage": "asset_banner-art"},
        "HeroScreen": {**text, "backgroundImage": "asset_banner-art", "image": "asset_hero-bg"},
        "HeroStats": {"title": "주말 데이터 수업", "accent": "", "description": "직접 해 봐요.", "button": button, "visual": {"kind": "color"}, "stats": []},
    }[kind]
    variant = {"HeroFull": "background", "HeroScreen": "screen", "HeroStats": "stats"}[kind]
    section = {"type": kind, "variant": variant, "props": props}
    reply["answer"] = {"changes": [{"op": "replace", "id": old["id"], "section": section}]}
    blocks = edit(deepcopy(page), request_, old["id"] if pick else None)["spec"]["blocks"]
    assert [b["type"] for b in blocks[:2]] == [header, kind]
    assert [b["id"] for b in blocks] == [b["id"] for b in page["blocks"]]
    assert blocks[2:] == page["blocks"][2:]
    guide = reply["message"].split("</섹션안내>")[0]
    assert all(f"- {name}: " in guide for name in ("HeroFull", "HeroStats", "HeroCenter", "HeroScreen"))

def center(hero):
    return {"id": hero["id"], "type": "HeroCenter", "variant": "plain", "props": {
        "title": "주말 데이터 수업", "description": "직접 해 봐요.",
        "button": {"label": "자세히 보기", "action": "open-apply"},
    }}


@components
def test_selected_hero_limits(reply, page, monkeypatch):
    from workers.ai.sections.edit import edit
    monkeypatch.setattr("workers.ai.sections.photos.find", lambda _: {
        "asset_hero-bg": "제품 화면 캡처",
        "asset_banner-art": "배경",
    })

    page["blocks"] = reply["blocks"]
    old = page["blocks"][1] = center(page["blocks"][1])
    request_ = "이거 다른 섹션으로 바꿔줘"
    section = {"type": "HeroScreen", "props": {
        "title": {"line1": "주말에 배우는", "line2": "데이터 수업"}, "description": "직접 해 봐요.",
        "primaryButton": old["props"]["button"], "backgroundImage": "asset_banner-art", "image": "asset_hero-bg",
    }}
    reply["answer"] = {"changes": [{"op": "replace", "id": old["id"], "section": section}]}
    for invalid in ("photo", "background-photo"):
        section["variant"] = invalid
        with pytest.raises(ValueError, match="첫 화면 후보"):
            edit(deepcopy(page), request_, old["id"])
    section["variant"] = "screen"
    changes = reply["answer"]["changes"]
    changes.append({"op": "setBrand", "brandColor": "#123ABC"})
    with pytest.raises(ValueError, match="첫 화면만"):
        edit(deepcopy(page), request_, old["id"])
    with pytest.raises(ValueError, match="첫 화면만"):
        edit(deepcopy(page), "첫 화면만 교체해줘")
    with pytest.raises(ValueError, match="첫 화면만"):
        edit(deepcopy(page), "대표 색은 그대로 두고 첫 화면만 교체해줘")
    with pytest.raises(ValueError, match="대표 색상만"):
        edit(deepcopy(page), "첫 화면은 그대로 두고 대표 색만 바꿔줘")
    both = edit(deepcopy(page), "메인 색상을 바꾸고 첫 화면도 교체해줘")["spec"]
    assert both["brandColor"] == "#123ABC" and both["blocks"][1]["type"] == "HeroScreen"
    changes[-1] = {"op": "remove", "id": page["blocks"][2]["id"]}
    with pytest.raises(ValueError, match="첫 화면만"):
        edit(deepcopy(page), request_, old["id"])
    changes.pop()

    menu = [{"label": "과정", "target": "CategoryCards", "children": [
        {"label": "교육과정", "target": "CategoryCards"},
        {"label": "수업안내", "target": "ClassCards"},
    ]}, {"label": "수업", "target": "ClassCards", "children": []}]
    page["blocks"][0].update(type="SiteHeaderMenu", variant="dropdown", props={"menu": deepcopy(menu)})
    changed = edit(deepcopy(page), request_, old["id"])["spec"]["blocks"]
    assert changed[0]["variant"] == "dropdown"
    assert changed[0]["props"]["menu"] == menu
    assert "HeroFull" not in reply["message"].split("</섹션안내>")[0]


@components
def test_hero_requires_enough_menu_targets(reply, page):
    from workers.ai.sections.edit import edit, usable

    header, hero, category, _, _, footer = reply["blocks"]
    header.update(type="SiteHeader", variant="menu", props={"menu": [{"label": "과정", "target": "CategoryCards"}]})
    page["blocks"] = [header, center(hero), category, footer]
    choices = usable({"sections": page["blocks"]}, "첫 화면 교체", {"a": "사진", "b": "사진"})
    assert not {"HeroFull", "HeroScreen"} & choices.keys()
    result = edit(page, "첫 화면을 배경 사진으로 바꿔줘")
    assert result["spec"] == page and "메뉴" in result["reason"]


@components
def test_edit_keeps_current_hero_variant():
    from workers.ai.sections.edit import usable

    photos = {"a": "예비 사진", "b": "예비 사진"}
    current = {"sections": [{"type": "HeroScreen", "variant": "background-photo"}]}
    assert set(usable(current, "제목을 바꿔줘", photos)["HeroScreen"]) == {"background-photo"}
    current["sections"][0]["variant"] = "photo"
    assert usable(current, "첫 화면 바꿔줘", photos)["HeroScreen"] == ["photo"]
    assert "HeroStats" not in usable(current, "후기를 넣어줘", photos)
    assert "AboutSection" in usable(current, "아래에 섹션을 추가해줘", photos, "HeroScreen")
    assert "AboutSection" not in usable(current, "다른 섹션으로 바꿔줘", photos, "HeroScreen")


def test_extra_page_undo_after_main_changed(page, tmp_path, monkeypatch):
    from packages.local import db, put
    from sites import AdditionalPage, checked_pages, store_pages

    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    site = "founder-a"
    with db() as conn:
        def save(spec):
            item = AdditionalPage(path="about", title="About", spec=spec)
            store_pages(conn, site, checked_pages(conn, site, [item]))

        put(conn, site, "draft", "current", {"spec": page})
        save(page)
        put(conn, site, "draft", "current", {"spec": A["spec"]})
        shortened = deepcopy(page)
        del shortened["blocks"][3]
        save(shortened)
        save(page)
