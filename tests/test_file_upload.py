"""Files attached with the + button: storing them and handing them to the AI (#128)."""

import base64
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import files
import pytest
from fastapi.testclient import TestClient
from main import app
from packages.sitespec import A
from PIL import Image
from workers.ai import edit, provider

control = TestClient(app)
a, b = "/v1/sites/founder-a/", "/v1/sites/founder-b/"
PAGE = {
    "schemaVersion": 1,
    "pageType": "landing",
    "blocks": [{"id": "title", "type": "heading", "text": "꽃집"}],
}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")


def picture(kind="JPEG", size=(40, 30), **options):
    out = io.BytesIO()
    Image.new("RGB", size, "red").save(out, kind, **options)
    return out.getvalue()


def upload(data, name="photo.jpg", key="k", owner="a", path=a):
    headers = {"Authorization": f"Bearer dev-{owner}", "Idempotency-Key": key}
    return control.post(path + "files", headers=headers, params={"name": name}, content=data)


def post(path, body, key="job"):
    headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": key}
    return control.post(a + path, headers=headers, json=body)


def stored(tmp_path, reply, site="founder-a"):
    return (tmp_path / "files" / site / reply.json()["fileId"]).read_bytes()


def test_image_is_stored_without_its_location(tmp_path):
    exif = Image.Exif()
    exif[0x010E] = "SECRET-PLACE"
    exif.get_ifd(0x8825)[1] = "N"
    data = picture(exif=exif, comment=b"SECRET-PLACE")
    assert b"SECRET-PLACE" in data
    reply = upload(data, "내 사진.JPG")
    assert reply.status_code == 201
    saved = stored(tmp_path, reply)
    assert reply.json() == {
        "fileId": reply.json()["fileId"], "name": "내 사진.JPG", "kind": "image", "size": len(saved),
    }
    image = Image.open(io.BytesIO(saved))
    assert (image.format, image.size, dict(image.getexif())) == ("WEBP", (40, 30), {})
    assert b"SECRET-PLACE" not in saved


def test_large_image_is_shrunk_and_transparency_kept(tmp_path):
    out = io.BytesIO()
    Image.new("RGBA", (4096, 1024), (0, 0, 0, 0)).save(out, "PNG")
    image = Image.open(io.BytesIO(stored(tmp_path, upload(out.getvalue(), "logo.png"))))
    assert (image.size, image.mode) == ((2048, 512), "RGBA")


def test_text_keeps_its_content(tmp_path):
    reply = upload("\ufeff<h1>꽃집</h1>".encode(), "index.html")
    assert (reply.status_code, reply.json()["kind"]) == (201, "text")
    assert stored(tmp_path, reply).decode() == "<h1>꽃집</h1>"


@pytest.mark.parametrize(
    ("data", "name", "status"),
    [
        (b"<svg/>", "logo.svg", 415),
        (b"MZ", "run.exe", 415),
        (b"text", "noextension", 415),
        (b"<script>alert(1)</script>", "photo.png", 415),
        (picture("GIF"), "photo.png", 415),
        (picture()[:200], "cut.jpg", 415),
        ("안녕".encode("cp949"), "old.txt", 415),
        (b"a\0b", "binary.txt", 415),
        (b" \n", "empty.txt", 422),
        (b"a" * (files.MAX_TEXT + 1), "long.txt", 413),
        (b"a" * (files.MAX_IMAGE + 1), "big.png", 413),
        (picture("PNG", (5001, 5000)), "bomb.png", 413),
    ],
)
def test_rejected_file_leaves_nothing(tmp_path, data, name, status):
    assert upload(data, name).status_code == status
    assert not (tmp_path / "files").exists()


def test_only_the_owner_uploads(tmp_path):
    assert upload(b"hi", "a.txt", owner="b").status_code == 403
    assert control.post(a + "files", params={"name": "a.txt"}, content=b"hi").status_code == 401
    assert not (tmp_path / "files").exists()


def test_resending_stores_one_file(tmp_path):
    first = upload(b"hi", "a.txt")
    assert upload(b"hi", "a.txt").json() == first.json()
    assert upload(b"other", "a.txt").status_code == 409
    assert len(list((tmp_path / "files/founder-a").iterdir())) == 1


def test_only_the_newest_files_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "KEEP", 2)
    ids = [upload(b"hi", "a.txt", str(i)).json()["fileId"] for i in range(3)]
    assert {p.name for p in (tmp_path / "files/founder-a").iterdir()} == set(ids[1:])
    assert post("generations", {"prompt": "꽃집", "fileIds": ids[:1]}).status_code == 422


def test_evicted_file_idempotency_key_returns_410_and_new_key_reuploads(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "KEEP", 2)
    first = upload(b"menu v1", "menu.txt", "k0")
    assert first.status_code == 201
    # Two newer files evict the first file from both files/current and disk.
    assert upload(b"second", "b.txt", "k1").status_code == 201
    assert upload(b"third", "c.txt", "k2").status_code == 201
    # Re-sending the same file with the evicted key must not return a deleted 201 ID.
    expired = upload(b"menu v1", "menu.txt", "k0")
    assert expired.status_code == 410
    assert "FILE_EXPIRED" in expired.json()["detail"]
    # Different payload with the old key is still a 409 key-reuse conflict.
    assert upload(b"different", "menu.txt", "k0").status_code == 409
    # Re-uploading with a fresh key succeeds and is immediately usable in generation.
    fresh = upload(b"menu v1", "menu.txt", "k-fresh")
    assert fresh.status_code == 201
    assert fresh.json()["fileId"] != first.json()["fileId"]
    assert post("generations", {"prompt": "꽃집", "fileIds": [fresh.json()["fileId"]]}).status_code == 202


def test_missing_disk_file_idempotency_key_returns_410(tmp_path):
    first = upload(b"hi", "a.txt", "k-disk")
    assert first.status_code == 201
    (tmp_path / "files/founder-a" / first.json()["fileId"]).unlink()
    assert upload(b"hi", "a.txt", "k-disk").status_code == 410


def test_failed_save_loses_no_file(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "KEEP", 1)
    kept = upload(b"hi", "a.txt", "1").json()["fileId"]

    def fail(*args):
        raise RuntimeError("disk full")

    monkeypatch.setattr(files, "put", fail)
    with pytest.raises(RuntimeError, match="disk full"):
        upload(b"new", "b.txt", "2")
    assert [p.name for p in (tmp_path / "files/founder-a").iterdir()] == [kept]


def test_upload_succeeds_when_an_old_file_cannot_be_removed(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(files, "KEEP", 1)
    old = upload(b"old", "a.txt", "1").json()["fileId"]

    def locked(*_, **__):
        raise PermissionError("locked")

    with monkeypatch.context() as m:
        m.setattr(Path, "unlink", locked)
        reply = upload(b"new", "b.txt", "2")
    assert reply.status_code == 201
    assert stored(tmp_path, reply) == b"new"
    assert old in caplog.text


def test_too_many_waiting_uploads(monkeypatch):
    monkeypatch.setattr(files, "waiting", files.MAX_WAITING)
    assert upload(b"hi", "a.txt").status_code == 429
    monkeypatch.setattr(files, "waiting", 0)
    assert upload(b"a" * (files.MAX_TEXT + 1), "a.txt").status_code == 413
    assert files.waiting == 0  # a refused upload gives its place back


def test_another_sites_file_cannot_be_used():
    file = upload(b"secret", "b.txt", owner="b", path=b).json()["fileId"]
    for i, ids in enumerate(([file], ["../founder-b/" + file], ["none"], [], ["x"] * 6)):
        reply = post("generations", {"prompt": "꽃집", "fileIds": ids}, str(i))
        assert reply.status_code == 422
    # A refused request leaves no job, so the same key can be used once it is right.
    assert post("generations", {"prompt": "꽃집"}, "0").status_code == 202


def test_files_reach_the_ai(monkeypatch):
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-key")
    sent = []

    def send(request, seconds):
        body = json.loads(request.data)
        sent.append(body)
        answer = PAGE
        if "changes" in body["instructions"]:
            answer = {"changes": [{"op": "text", "id": "title", "text": "수업 3회"}], "reason": None}
        part = {"type": "output_text", "text": json.dumps(answer, ensure_ascii=False)}
        output = [{"type": "message", "content": [part]}]
        return json.dumps({"status": "completed", "output": output}).encode()

    monkeypatch.setattr(provider, "send", send)
    image = upload(picture(), key="1").json()["fileId"]
    text = upload("3회 수업".encode(), "notes.txt", "2").json()["fileId"]

    job = post("generations", {"prompt": "꽃집", "fileIds": [image, text]}).json()["jobId"]
    parts = sent[0]["input"][0]["content"]
    assert [p["type"] for p in parts] == ["input_text", "input_image", "input_text"]
    head, _, data = parts[1]["image_url"].partition(",")
    assert head == "data:image/webp;base64"
    assert Image.open(io.BytesIO(base64.b64decode(data))).size == (40, 30)
    assert json.loads(parts[2]["text"]) == {"attachment": "notes.txt", "text": "3회 수업"}
    assert sent[0]["instructions"] == provider.RULES + provider.ATTACHED

    # The number 3 comes only from the attached text, so the number check must know it.
    change = {"revision": 1, "spec": PAGE, "request": "수업 횟수를 넣어줘", "fileIds": [text]}
    new = post(f"generations/{job}/edits", change, "edit").json()["jobId"]
    reply = control.get(f"{a}generations/{new}", headers={"Authorization": "Bearer dev-a"})
    assert reply.json()["spec"]["blocks"][0]["text"] == "수업 3회"
    assert "3회 수업" in sent[1]["input"]


def test_attached_answers_are_not_asked_again(monkeypatch):
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setattr(provider, "generate", lambda *_, **__: PAGE)
    notes = "토요일 오전 10시, 서울 마포구 작업실, 참가비 50,000원. 꽃다발 만들기, 꽃 포장, 관리법 안내"
    text = upload(notes.encode(), "안내.TXT", "1").json()["fileId"]
    css = upload("body { margin: 0; }\nh1 { color: red; }".encode(), "a.css", "2").json()["fileId"]
    code = upload(b"def ratio(): return 1/2", "a.py", "3").json()["fileId"]
    asked = []
    for key, ids in (("typed", None), ("code", [css, code]), ("attached", [text])):
        body = {"prompt": "첨부한 안내문으로 만들어줘", **({"fileIds": ids} if ids else {})}
        job = post("generations", body, key).json()["jobId"]
        reply = control.get(f"{a}generations/{job}", headers={"Authorization": "Bearer dev-a"})
        asked.append([q["id"] for q in reply.json()["questions"]])
    assert len(asked[0]) == 3
    assert asked[1] == asked[0]  # code answers nothing
    assert asked[2] == ["reviews"]


def test_files_reach_section_pages(monkeypatch):
    # The section code needs private components, so stand-ins check what the jobs hand over.
    monkeypatch.setattr("jobs.require_receipt", lambda: {})
    page = {"schemaVersion": 2, "pageType": "landing", "siteName": "꽃집", "theme": "clean-blue"}
    page["blocks"] = [{"id": "el_001", "type": "CategoryCards", "variant": "basic", "props": {}}]
    seen = []

    def made(*_, files, **__):
        seen.append(files)
        return {"spec": page, "reason": None}

    for name in ("generate", "edit"):
        stand_in = SimpleNamespace(**{name: made})
        monkeypatch.setitem(sys.modules, "workers.ai.sections." + name, stand_in)
    monkeypatch.setenv("GRIGO_SECTIONS", "1")
    text = upload("3회 수업".encode(), "notes.txt").json()["fileId"]
    job = post("generations", {"prompt": "꽃집", "fileIds": [text]}).json()["jobId"]
    change = {"revision": 1, "spec": page, "request": "줄여줘", "fileIds": [text]}
    assert post(f"generations/{job}/edits", change, "edit").status_code == 202
    assert seen == [[("notes.txt", "3회 수업")]] * 2


def test_requests_without_files_are_unchanged(monkeypatch):
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-key")
    sent = []
    monkeypatch.setattr(provider, "send", lambda r, s: sent.append(json.loads(r.data)) or b"{}")
    for call in (lambda: provider.generate("꽃집"), lambda: edit.edit(PAGE, "줄여줘")):
        with pytest.raises(Exception, match="provider"):
            call()
    assert sent[0]["input"] == "꽃집"
    assert [s["instructions"] for s in (sent[0], sent[-1])] == [provider.RULES, edit.RULES]


@pytest.mark.parametrize("auth", ["bearer", "iam"])
def test_bedrock_gets_the_image_again_on_retry(monkeypatch, auth):
    monkeypatch.setenv("GRIGO_AI_MODE", "real")
    monkeypatch.setenv("GRIGO_AI_AUTH", auth)
    monkeypatch.setenv("GRIGO_AI_MODEL", "model")
    monkeypatch.setenv("GRIGO_AI_REGION", "ap-northeast-2")
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "synthetic" if auth == "bearer" else "")
    sent = []

    def answer(body):
        sent.append(body["messages"][0]["content"])
        text = json.dumps(PAGE) if len(sent) == 2 else "not json"
        content = {"message": {"content": [{"text": text}]}}
        return json.dumps({"output": content, "stopReason": "end_turn"}).encode()

    monkeypatch.setattr(provider, "send", lambda r, s: answer(json.loads(r.data)))
    monkeypatch.setattr(provider, "send_iam", lambda m, r, body, s: answer(body))
    assert provider.generate(A["prompt"], files=[("x.png", b"webp")]) == PAGE
    data = b"webp" if auth == "iam" else base64.b64encode(b"webp").decode()
    image = {"image": {"format": "webp", "source": {"bytes": data}}}
    assert [parts[1] for parts in sent] == [image, image]
    assert "이전 응답" in sent[1][2]["text"]


def test_cli_mode_says_no_to_images(monkeypatch):
    monkeypatch.setenv("GRIGO_AI_MODE", "cli")
    monkeypatch.setattr(provider.subprocess, "run", None)
    with pytest.raises(RuntimeError, match="cannot read images"):
        provider.generate("꽃집", files=[("x.png", b"webp")])
