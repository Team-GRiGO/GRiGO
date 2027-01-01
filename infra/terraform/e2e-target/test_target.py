"""Offline target tests. Never create a session, access AWS, or sign anything."""

import json
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path

import prepare
import pytest

SHA = "1" * 40
ORIGIN = "https://dexampleonly1.cloudfront.net"
PAGE = "_next/static/chunks/app/page-123456abcdef.js"
ENTRY = (
    '<title>GRiGO</title><input placeholder="어떤 홈페이지를 만들고 싶으세요?">'
    f'<script src="/{PAGE}"></script><script>self.__next_f = []</script>'
)


def write(root, name, contents):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(contents.encode() if isinstance(contents, str) else contents)


@pytest.fixture
def studio(tmp_path):
    write(tmp_path, "index.html", ENTRY)
    write(tmp_path, PAGE, f'fetch("{ORIGIN}/v1/auth/me")')
    write(tmp_path, "grigo-chatbot-icon.png", b"synthetic")
    for path in ["admin.html", "sections/page.js", PAGE + ".map", ".env", "v1/auth/me", "release.txt"]:
        write(tmp_path, path, "never copy this")
    return tmp_path


def test_only_referenced_home_files_and_anonymous_guest_are_exported(studio):
    files, raw = prepare.bundle(studio, SHA, ORIGIN)
    assert set(files) == {"index.html", PAGE, "grigo-chatbot-icon.png", "release.txt", "v1/auth/me"}
    assert files["v1/auth/me"] == b"{}" and files["release.txt"] == (SHA + "\n").encode()
    manifest = json.loads(raw)
    assert manifest["origin"] == ORIGIN and manifest["sha"] == SHA
    assert len(manifest["scripts"]) == 1
    assert all(prepare.digest(data) == manifest["files"][path] for path, data in files.items())


def test_only_the_os_temp_root_is_normalized_before_building(studio, monkeypatch):
    fresh = studio / "fresh"
    fresh.mkdir()
    alias = fresh / ".." / "fresh"
    monkeypatch.setattr(prepare.tempfile, "TemporaryDirectory", lambda **kw: nullcontext(str(alias)))
    monkeypatch.setattr(prepare, "REVIEW", studio / "local-review")
    monkeypatch.setattr(sys, "argv", ["prepare.py", "--sha", SHA, "--origin", ORIGIN, "--offline"])

    def fake_build(sha, origin, temp, offline):
        assert temp == fresh.resolve(strict=True) and offline
        return prepare.bundle(studio, sha, origin)

    monkeypatch.setattr(prepare, "build", fake_build)
    prepare.main()
    assert prepare.check(prepare.REVIEW / SHA, SHA, ORIGIN)[0] == 5


def test_link_inside_the_build_is_still_rejected(studio, monkeypatch):
    linked = studio / PAGE
    source = studio / "another.js"
    source.write_bytes(linked.read_bytes())
    linked.unlink()
    try:
        linked.symlink_to(source)
    except OSError as error:
        if getattr(error, "winerror", None) != 1314:
            raise
        # Windows without the symlink privilege: model the same resolve result.
        linked.write_bytes(source.read_bytes())
        resolve = Path.resolve
        monkeypatch.setattr(Path, "resolve", lambda path, **kw: source if path == linked else resolve(path, **kw))
    with pytest.raises(ValueError, match="Linked or missing asset"):
        prepare.bundle(studio, SHA, ORIGIN)


def test_export_ignores_only_known_font_preload_and_stylesheet(studio):
    preload = f'<link rel="preload" as="style" href="{prepare.FONT}">'
    style = f'<link rel="stylesheet" href="{prepare.FONT}">'
    write(studio, "index.html", ENTRY + preload + style)
    files, _ = prepare.bundle(studio, SHA, ORIGIN)
    assert not any(path.startswith("http") for path in files)
    write(studio, "index.html", ENTRY + preload.replace("cdn.jsdelivr.net", "example.org"))
    with pytest.raises(ValueError):
        prepare.bundle(studio, SHA, ORIGIN)


@pytest.mark.parametrize("origin", [
    "https://grigo.site", "https://api.grigo.site", "https://staging.grigo.site",
    "https://dexampleonly2.cloudfront.net", ORIGIN + "/login", ORIGIN + ".example.org",
])
def test_production_origins_and_other_distributions_fail(studio, origin):
    with pytest.raises(ValueError):
        prepare.bundle(studio, SHA, origin)


@pytest.mark.parametrize("url", [
    "//example.org/script.js", "https://example.org/script.js", "/admin.html", "/sections/page.js",
    "/_next/static/chunks/app/admin/page-abcd.js", "/_next/static/chunks/app/page-abcd.js.map",
    "/../../out/secret.js", "/v1/auth/google/start",
])
def test_unreviewed_dependencies_do_not_leave_the_build_folder(studio, url):
    write(studio, "index.html", ENTRY + f'<script src="{url}"></script>')
    with pytest.raises(ValueError):
        prepare.bundle(studio, SHA, ORIGIN)


@pytest.mark.parametrize("unsafe", [
    "https://api.grigo.site/v1/auth/me", "sourceMappingURL=data:...", "http://127.0.0.1:8000/",
    "-----BEGIN " + "PRIVATE KEY-----",
])
def test_sensitive_or_connected_code_is_rejected(studio, unsafe):
    write(studio, PAGE, ORIGIN + unsafe)
    with pytest.raises(ValueError):
        prepare.bundle(studio, SHA, ORIGIN)


@pytest.mark.parametrize("wrong", ["v1/auth/me", "release.txt", PAGE, "manifest.json", "new.js"])
def test_modified_review_needs_new_approval(studio, wrong):
    files, raw = prepare.bundle(studio, SHA, ORIGIN)
    reviewed = studio / "review"
    for name, value in files.items():
        write(reviewed / "files", name, value)
    write(reviewed, "manifest.json", raw)
    assert prepare.check(reviewed, SHA, ORIGIN) == (len(files), prepare.digest(raw))
    write(reviewed if wrong == "manifest.json" else reviewed / "files", wrong, "changed")
    with pytest.raises(ValueError):
        prepare.check(reviewed, SHA, ORIGIN)


def test_edge_guard_denies_unlisted_paths_methods_expiration_and_cookie_omissions():
    # Dummy cookies test structure only. Signature verification belongs to CloudFront.
    code = Path(__file__).with_name("guard.js.tftpl").read_text(encoding="utf8")
    code = code.replace("${paths}", json.dumps(["/index.html", "/v1/auth/me", "/release.txt"]))
    code = code.replace("${expires}", '"2030-01-08T00:00:00Z"')
    checks = """
    const assert = require("node:assert/strict");
    const deadline = Date.parse("2030-01-08T00:00:00Z");
    Date.now = () => deadline - 1;
    const cookies = {};
    for (const name of ["Policy", "Signature", "Key-Pair-Id"]) {
        cookies["CloudFront-" + name] = {value: "dummy"};
    }
    const run = (uri, overrides={}) => handler({request:{uri, cookies, method:"GET", ...overrides}});
    assert.equal(run("/").uri, "/index.html");
    assert.equal(run("/v1/auth/me").uri, "/v1/auth/me");
    assert.equal(run("/release.txt", {method:"HEAD"}).uri, "/release.txt");
    for (const path of ["/admin", "/v1/auth/google/start", "/v1/auth/kakao/start",
       "/v1/admin/cognito/start", "/v1/sites", "/sections/page.js", "/../index.html",
       "/%2e%2e/index.html", "/index.html/", "/v1/auth/me/"]) {
        assert.equal(run(path).statusCode, 403);
    }
    for (const name of Object.keys(cookies)) {
        assert.equal(run("/", {cookies: {...cookies, [name]:undefined}}).statusCode, 403);
    }
    assert.equal(run("/", {cookies:{}}).statusCode, 403);
    assert.equal(run("/", {querystring:{Signature:{value:"dummy"}}}).statusCode, 403);
    assert.equal(run("/", {method:"POST"}).statusCode, 403);
    Date.now = () => deadline;
    assert.equal(run("/release.txt").statusCode, 403);
    assert.equal(run("/").headers["cache-control"].value, "no-store");
    """
    subprocess.run(["node", "-"], input=code + checks, text=True, timeout=10, check=True)
