import importlib.util
import json
import re
import shutil
import subprocess
import sys
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError, NoCredentialsError

ROOT = Path(__file__).resolve().parents[1]
UI = Path("apps/studio/public/sections")
WEB = Path("apps/runtime-web/public/sections")
AI = Path("workers/ai/sections/components")
PHOTOS = "assets/image-set/images/"
PHOTO, MADE_BY_AI = PHOTOS + "cafe/01.webp", PHOTOS + "cafe/02.webp"
COLORS = "docs/src/content/docs/colors.mdx"
HUES = ["blue", "green", "red", "orange", "yellow", "pink", "purple", "gray"]
STEPS = ["050", "100", "150", "200", "250", "300", "400", "500", "600", "700", "800", "900", "950"]
ACCOUNT = "123456789012"
BUCKET = f"grigo-{ACCOUNT}-components"
ARN = f"arn:aws:iam::{ACCOUNT}:role/private"


def snapshot(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes()
            for p in folder.rglob("*") if p.is_file()}


def git(repo, *args):
    return subprocess.check_output([
        "git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
        "-c", "commit.gpgsign=false", "-c", "core.autocrlf=true", *args,
    ], cwd=repo).decode().strip()


@pytest.fixture
def release(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path.parent)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("components.py", "sync-components.mjs"):
        shutil.copy(ROOT / "scripts" / name, scripts)
    page = tmp_path / "packages/renderer/section-page.js"
    page.parent.mkdir(parents=True)
    page.write_bytes(b"// page\n")
    spec = importlib.util.spec_from_file_location("components", scripts / "components.py")
    c = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(c)
    assert (c.ROOT, c.LOCK, c.OUT) == (tmp_path, tmp_path / "components.lock.json", tmp_path / ".components")

    repo = tmp_path / "local clone"
    files = {
        PHOTO: b"\xff\xd8\x00",
        MADE_BY_AI: b"ai",
        "assets/image-set/assets.json": json.dumps({"topics": {"cafe": {
            "assets": ["asset_stock_cafe__01", "asset_stock_cafe__02"]}}, "assets": [
            {"id": "asset_stock_cafe__01", "file": "cafe/01.webp", "source": "pixabay", "license": c.PHOTO_LICENSE},
            {"id": "asset_stock_cafe__02", "file": "cafe/02.webp", "source": "ai"},
        ]}).encode(),
        "assets/image-set/metadata.json": json.dumps({"items": [
            {"image_id": "cafe__01", "relative_path": "cafe/01.webp", "source_type": "pixabay",
             "license": c.PHOTO_LICENSE, "source_page_url": "https://pixabay.com/test"}
        ]}).encode(),
        "package.json": b'{"type":"module"}',
        "review/site.html": b'<link rel="stylesheet" href="../z.css">\n'
                            b'<link rel="stylesheet" href="https://fonts.test/a">\n'
                            b'<link rel="stylesheet" href="../a.css">\n'
                            b"  import { initTabs } from '../components/tabs.js';\n",
        "components/tabs.js": b"export function initTabs() {}\n",
        "review/render.js": b"export function render() {}\n",
        "z.css": b"@import url('https://fonts.test/b');\n.z {}\n",
        "a.css": b"@import url('https://fonts.test/c');\n.a {}\n",
        "review/parts.js": b"export const icons={i:1}, graphics={g:2}, socialIcons={s:3};\n",
        "review/assets/별.svg": b"<svg/>",
        "dist/catalog.json": json.dumps({"$defs": {
            "Section": {"anyOf": [{"$ref": "#/$defs/Cards"}]},
            "Title": {"type": "string", "maxLength": 24},
            "Cards": {"properties": {"props": {"properties": {"items": {"type": "array", "items": {"properties": {
                "title": {"$ref": "#/$defs/Title"},
                "image": {"type": "string", "maxLength": 60, "pattern": "^asset_"},
            }}}}}}},
        }}).encode(),
        "catalog/instructions.md": b"# Instructions\n",
        "tools/build.py": b"import sys\nimport ai_examples\nimport ai_text\n\nprint(1)\n",
        "examples/demo.json": b'{"demo":true}\n',
        COLORS: "".join(
            f"| {step} | `#F5F7FF` | 1.07 | 19.60 | `--site-{hue}-{step}` |\n"
            for hue in HUES for step in STEPS
        ).encode(),
    }
    for path, data in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_bytes(data)
    git(repo, "init", "-q")
    git(repo, "add", "-f", ".")
    git(repo, "commit", "-qm", "release")
    commit = git(repo, "rev-parse", "HEAD")
    sums = "".join(f"{sha256(files[p]).hexdigest()}  ./{p}\n" for p in sorted(files, key=str.encode)).encode()
    images = git(repo, "rev-parse", "HEAD:" + PHOTOS.rstrip("/"))
    approved = {"asset_stock_cafe__01": ["cafe/01.webp", sha256(files[PHOTO]).hexdigest()]}
    policy = {"count": 1, "sha256": sha256(json.dumps(approved, separators=(",", ":")).encode()).hexdigest(),
              "withheld": []}
    lock = {"commit": commit, "sha256": sha256(sums).hexdigest(), "images": images, "photos": policy}
    c.LOCK.write_text(json.dumps(lock), encoding="utf8")
    for old in (c.OUT / "old", tmp_path / UI / "old.css", tmp_path / AI / "examples/old.json"):
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b"{}")
    return SimpleNamespace(c=c, repo=repo, files=files, sums=sums, lock=lock)


@pytest.mark.parametrize("pin", [False, True])
def test_local_commit(release, pin):
    c, repo = release.c, release.repo
    git(repo, "tag", "stable")
    (repo / "a.css").write_bytes(b"new\r\n")
    git(repo, "commit", "-qam", "next")
    (repo / "a.css").write_bytes(b"dirty\r\n")
    args = [sys.executable, c.ROOT / "scripts/components.py", repo]
    if pin:
        c.LOCK.write_bytes(b"{}")
        review = c.ROOT / "private-review"
        review.mkdir()
        (review / "catalog.json").write_bytes(json.dumps({"items": [{
            "asset_id": "asset_stock_cafe__01", "relative_path": "cafe/01.webp",
            "source_type": "pixabay", "source_page_url": "https://pixabay.com/test",
            "sha256": sha256(release.files[PHOTO]).hexdigest(),
        }]}).encode())
        (review / "hold.json").write_bytes(b'{"items":[]}')
        args.extend(["--pin", "stable", "--photo-review", review])
    subprocess.run(args, check=True)
    assert json.loads(c.LOCK.read_bytes()) == release.lock
    assert snapshot(c.OUT) == {k: v for k, v in release.files.items() if k != MADE_BY_AI}
    assert snapshot(c.ROOT / UI) == snapshot(c.ROOT / WEB)
    assert (c.ROOT / WEB / "photos/stock_cafe__01.webp").read_bytes() == release.files[PHOTO]


@pytest.mark.parametrize("failure", [None, "manifest", "file", "photo", "NoSuchKey", "AccessDenied", "credentials"])
def test_s3(release, monkeypatch, capsys, failure):
    c = release.c
    prefix = f"releases/{release.lock['commit']}/"
    stored = lambda k: f"images/{release.lock['images']}/{k.removeprefix(PHOTOS)}" if k.startswith(PHOTOS) else prefix + k
    objects = {stored(k): v for k, v in release.files.items()}
    objects[prefix + "SHA256SUMS"] = release.sums
    if failure == "manifest":
        objects[prefix + "SHA256SUMS"] = release.sums.split(b"\n", 1)[1]
    if failure == "file":
        objects[prefix + "a.css"] = b"changed"
    if failure == "photo":
        objects[stored(PHOTO)] = b"changed"
    fetched = set()

    def identity():
        if failure == "credentials":
            raise NoCredentialsError()
        return {"Account": ACCOUNT}

    def get_object(*, Bucket, Key):
        assert Bucket == BUCKET
        fetched.add(Key)
        if Key == prefix + "a.css" and failure in ("NoSuchKey", "AccessDenied"):
            error = {"Code": failure, "Message": f"{ARN} cannot read {BUCKET}"}
            raise ClientError({"Error": error}, "GetObject")
        return {"Body": BytesIO(objects[Key])}

    clients = {"sts": SimpleNamespace(get_caller_identity=identity),
               "s3": SimpleNamespace(get_object=get_object)}
    monkeypatch.setattr(c.boto3, "client", lambda service, **kwargs: clients[service])
    if failure:
        before = snapshot(c.OUT), snapshot(c.ROOT / UI), snapshot(c.ROOT / AI)
        with pytest.raises(SystemExit) as exc:
            c.main(["--s3"])
        assert isinstance(exc.value.code, str) and exc.value.code.strip()
        assert (snapshot(c.OUT), snapshot(c.ROOT / UI), snapshot(c.ROOT / AI)) == before
        message = str(exc.value)
    else:
        c.main(["--s3"])
        assert fetched == set(objects) - {stored(MADE_BY_AI)}
        assert snapshot(c.OUT) == {k: v for k, v in release.files.items() if k != MADE_BY_AI}
        assert (c.ROOT / AI / "palette.json").is_file()
        assert (c.ROOT / UI / "photos/stock_cafe__01.webp").is_file()
        assert not (c.ROOT / WEB).exists()  # one address serves both apps there
        message = ""
    assert stored(MADE_BY_AI) not in fetched
    out, err = capsys.readouterr()
    for secret in (ACCOUNT, BUCKET, ARN, "arn:aws:"):
        assert secret not in out + err + message


def sync(c):
    return subprocess.run(["node", c.ROOT / "scripts/sync-components.mjs", c.OUT, "studio"], check=False)


def test_sync(release):
    c = release.c
    shutil.copytree(release.repo, c.OUT, ignore=shutil.ignore_patterns(".git"), dirs_exist_ok=True)
    sync(c).check_returncode()
    ui, ai = c.ROOT / UI, c.ROOT / AI
    css = (ui / "site.css").read_text(encoding="utf8")
    assert css.index(".z {}") < css.index(".a {}")
    assert "@import" not in css
    assert (ui / "start.js").read_text(encoding="utf8") == (
        'import { initTabs } from "./components/tabs.js";\n'
        "export const start = [initTabs];\n"
        'export const fonts = ["https://fonts.test/a","https://fonts.test/b","https://fonts.test/c"];\n'
    )
    assert (ui / "lengths.js").read_text(encoding="utf8") == 'export default {"Cards":{"items.title":24}};\n'
    assert (ui / "page.js").read_bytes() == b"// page\n"
    for name in ("review/render.js", "review/parts.js", "components/tabs.js"):
        assert (ui / name).read_bytes() == release.files[name]
    assert (ui / "assets/별.svg").read_bytes() == b"<svg/>"
    assert not (ui / "old.css").exists()
    inventory = json.loads((ai / "photos.json").read_bytes())
    assert inventory["assets"] == json.loads(release.files["assets/image-set/assets.json"])["assets"][:1]
    assert inventory["topics"]["cafe"]["assets"] == ["asset_stock_cafe__01"] and inventory["count"] == 1
    assert json.loads((ai / "palette.json").read_bytes()) == {
        hue: [{"step": step, "hex": "#F5F7FF", "white": 1.07} for step in STEPS]
        for hue in HUES
    }
    assert (ai / "catalog.json").read_bytes() == release.files["dist/catalog.json"]
    assert (ai / "instructions.md").read_bytes() == release.files["catalog/instructions.md"]
    assert (ai / "build.py").read_bytes() == b"import sys\nprint(1)\n"
    assert snapshot(ai / "examples") == {"demo.json": release.files["examples/demo.json"]}


@pytest.mark.parametrize("bad", ["seven hues", "short", "long", "missing css"])
def test_sync_failure_preserves_outputs(release, bad):
    c = release.c
    shutil.copytree(release.repo, c.OUT, ignore=shutil.ignore_patterns(".git"), dirs_exist_ok=True)
    rows = release.files[COLORS].splitlines(keepends=True)
    if bad == "missing css":
        (c.OUT / "a.css").unlink()
    else:
        invalid = {"seven hues": rows[:-13], "short": rows[:-1], "long": rows + rows[-1:]}
        (c.OUT / COLORS).write_bytes(b"".join(invalid[bad]))
    before = snapshot(c.ROOT / UI), snapshot(c.ROOT / AI)
    assert sync(c).returncode != 0
    assert (snapshot(c.ROOT / UI), snapshot(c.ROOT / AI)) == before


def test_only_reviewed_files_are_fetched_and_selectable(release):
    c = release.c
    files = dict(release.files)
    inventory = json.loads(files[c.PHOTO_LIST])
    metadata = json.loads(files[c.PHOTO_META])
    review = c.ROOT / "private-review"
    review.mkdir()
    approved, held = [], []
    # Two approved IDs share a documented image. Another ID remains on hold
    # even after receiving that same file with a URL. The last lacks a source.
    for index in (1, 3, 4, 5):
        key = f"shop__0{index}" if index > 1 else "cafe__01"
        ident = "asset_stock_" + key
        path = key.replace("__", "/") + ".webp"
        url = "https://pixabay.com/example" if index in {1, 4} else None
        if index > 1:
            files[PHOTOS + path] = files[PHOTO] if index != 5 else b"unknown"
            inventory["assets"].append({"id": ident, "source": "pixabay", "file": path, "license": c.PHOTO_LICENSE})
            inventory["topics"].setdefault("shop", {"assets": []})["assets"].append(ident)
            metadata["items"].append({
                "image_id": key, "source_type": "pixabay", "relative_path": path,
                "license": c.PHOTO_LICENSE, "source_page_url": url,
            })
        if index in {1, 3}:
            approved.append({
                "asset_id": ident, "source_type": "pixabay", "source_page_url": "https://pixabay.com/example",
                "relative_path": path, "sha256": c.digest(files[PHOTOS + path]),
            })
        else:
            held.append({"asset_id": ident})
    files[c.PHOTO_LIST] = json.dumps(inventory).encode()
    files[c.PHOTO_META] = json.dumps(metadata).encode()
    (review / "catalog.json").write_text(json.dumps({"items": approved}))
    (review / "hold.json").write_text(json.dumps({"items": held}))
    hashes = {k: c.digest(v) for k, v in files.items()}
    files[c.SUMS] = "".join(f"{hashes[p]}  ./{p}\n" for p in sorted(files)).encode()
    lock = {"sha256": c.digest(files[c.SUMS])}
    c.reviewed_photos(files, hashes, lock, review)
    assert lock["photos"]["count"] == 2
    assert "shop" not in json.dumps(lock) and "cafe" not in json.dumps(lock)
    fetched = set()

    def read(path):
        fetched.add(path)
        return files[path]

    c.download(read, lock)
    assert {path for path in fetched if path.startswith(PHOTOS)} == {PHOTO, PHOTOS + "shop/03.webp"}
    sync(c).check_returncode()
    c.record_release(lock, ["studio"])
    actual = json.loads((c.AI / "photos.json").read_bytes())
    assert actual["topics"]["shop"]["assets"] == ["asset_stock_shop__03"]
    assert actual["topics"]["cafe"]["assets"] == ["asset_stock_cafe__01"]
    assert len(list((c.ROOT / UI / "photos").iterdir())) == 2

    # A changed policy cannot fetch an unreviewed object, even if its hash is listed.
    fetched.clear()
    lock["photos"]["withheld"] = []
    with pytest.raises(SystemExit, match="Photo approval changed"):
        c.download(read, lock)
    assert not any(path.startswith(PHOTOS) for path in fetched)


def test_restore_previous_pin_and_reject_changed_photo_before_replacing_outputs(release):
    c, repo = release.c, release.repo
    c.main([str(repo)])
    original = snapshot(c.ROOT / UI)
    (repo / "a.css").write_bytes(b"body { color: blue }\n")
    git(repo, "commit", "-qam", "next")
    c.main([str(repo), "--pin", "HEAD"])
    assert snapshot(c.ROOT / UI) != original
    c.main([str(repo), "--pin", release.lock["commit"]])
    assert json.loads(c.LOCK.read_bytes()) == release.lock
    assert snapshot(c.ROOT / UI) == original
    (repo / PHOTO).write_bytes(b"unreviewed replacement")
    git(repo, "commit", "-qam", "changed photo")
    with pytest.raises(SystemExit, match="Photo approval changed"):
        c.main([str(repo), "--pin", "HEAD"])
    assert json.loads(c.LOCK.read_bytes()) == release.lock
    assert snapshot(c.ROOT / UI) == original


def test_export_check_covers_both_apps_and_private_data(release):
    c = release.c
    c.main([str(release.repo)])
    for app in c.APPS:
        base = c.ROOT / "apps" / app
        shutil.copytree(base / "public", base / "out")
        (base / "out/index.html").write_text("public")
    c.main(["--check-export"])
    studio = c.ROOT / "apps/studio/out"
    visitor = c.ROOT / "apps/runtime-web/out"
    for path, body in [
        (c.LOCK, b"{}"),
        (c.AI / "catalog.json", b"changed"),
        (studio / "sections/site.css", b"stale"),
        (visitor / "sections/photos/stock_cafe__01.webp", b"replacement"),
        (visitor / "other.js", (c.AI / "catalog.json").read_bytes()),
        (studio / "old-chunk.map", b"source"),
        (visitor / "old-chunk.js", b"ghp_" + b"a" * 36),
        (studio / "index.html", b"workers/ai/sections/components/"),
    ]:
        before = path.read_bytes() if path.exists() else None
        path.write_bytes(body)
        with pytest.raises(SystemExit) as exc:
            c.main(["--check-export"])
        assert "ghp_" not in str(exc.value)
        if path == visitor / "old-chunk.js":
            assert "runtime-web/" in str(exc.value) and "old-chunk.js" in str(exc.value)
        if before is None:
            path.unlink()
        else:
            path.write_bytes(before)
    c.main(["--check-export"])


def test_real_lock():
    lock = json.loads((ROOT / "components.lock.json").read_bytes())
    assert re.fullmatch("[0-9a-fA-F]{40}", lock["commit"])
    assert re.fullmatch("[0-9a-fA-F]{64}", lock["sha256"])
    assert re.fullmatch("[0-9a-fA-F]{40}", lock["images"])
    assert re.fullmatch("[0-9a-f]{64}", lock["photos"]["sha256"])
    assert lock["photos"]["count"] > 0


def test_deploy():
    script = (ROOT / "infra/ec2/deploy.sh").read_text(encoding="utf8")
    commands = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
    fetch = commands.index("scripts/components.py --s3")
    assert commands.index("uv sync") < fetch < commands.index("infra/ec2/build.sh")
    assert commands.index("infra/ec2/build.sh") < commands.index("cp -R") < commands.index("--check-export")
    assert commands.index("--check-export") < commands.index("trap rollback ERR")
    assert 'rds_marker="$unit_file.d/90-rds-required.conf"' in commands
    check = commands[commands.index("check_saved_pages()"):commands.index("point_nginx()")]
    assert check.index("EnvironmentFile=/etc/grigo/alpha.env") < check.index('if [[ "$check_storage" = rds ]]')
    assert check.index('if [[ "$check_storage" = rds ]]') < check.index("EnvironmentFile=/etc/grigo/rds.env")
    assert 'systemd-run --quiet --wait --collect --uid=ssm-user' in check and '"${settings[@]}"' in check
    assert 'GRIGO_PREFLIGHT_STORAGE="$check_storage"' in check and "return 1" in check
    assert "source " not in check and "GRIGO_RDS_" not in check
    assert commands.index('if [[ "$check_storage" = rds ]]; then check_saved_pages; fi') < commands.index("trap rollback ERR")
    rollback = commands[commands.index("rollback()"):commands.index('if [ "$new" = 8010 ]')]
    assert 'point_nginx "$new" "$old"' in rollback and "check_saved_pages" not in rollback
    assert "--check-export >export-check.log 2>&1" in commands
    assert "-E -s -m scripts.check_saved_components >>export-check.log 2>&1" in commands
    assert 'if [ "$2" = "$new" ]; then check_saved_pages; fi' in commands
    switch = commands.index('point_nginx "$old" "$new"')
    assert switch < commands.index("check_saved_pages", switch) < commands.rindex("trap - ERR")
    line = commands[fetch:].splitlines()[0].split("||")[0]
    assert re.search(r"(?:&>>?\s*\S+\.log|>>?\s*\S+\.log\s+2>&1)", line)
    assert commands.index("trap rollback ERR") < commands.index("/v1/admin/cognito/start")
    assert commands.index("Operator Cognito preflight failed") < commands.index('point_nginx "$old" "$new"')


def test_deploy_guard_order():
    script = (ROOT / "infra/ec2/deploy.sh").read_text(encoding="utf8")
    marker = '"$dir/.deploy-pending"'
    rollback = script[script.index("rollback()"):script.index('if [ "$new" = 8010 ]')]
    assert ".deploy-pending" not in rollback
    assert script.count(marker) == 2
    lock = script.index("touch " + marker)
    start = script.index('systemctl enable --now "grigo-web@$new"')
    probe = script.index('http://127.0.0.1:$new/v1/sites')
    switch = script.index('point_nginx "$old" "$new"')
    stop = script.index('systemctl disable --now "$old_unit"')
    unlock = script.index("rm " + marker)
    assert lock < start < probe < switch < script.index("check_saved_pages", switch) < script.rindex("trap - ERR")
    assert script.rindex("trap - ERR") < stop < script.rindex("check_saved_pages") < unlock < script.index('echo "DEPLOYED')


def test_generated_files_ignored():
    paths = [".components/a.css", ".local-data/component-release.json",
             f"{UI.as_posix()}/site.css", f"{WEB.as_posix()}/photos/a.webp"]
    paths.extend(f"{AI.as_posix()}/{name}" for name in (
        "catalog.json", "instructions.md", "palette.json", "build.py", "examples/demo.json"
    ))
    ignored = subprocess.check_output(["git", "check-ignore", *paths], cwd=ROOT, text=True)
    assert set(ignored.splitlines()) == set(paths)
