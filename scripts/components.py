"""components.lock.json에 적힌 버전의 컴포넌트를 받아 AI와 화면이 쓸 파일을 만든다.

    python scripts/components.py --s3                                  서버: 비공개 S3에서
    python scripts/components.py ../GRiGO-components                   내 컴퓨터: 옆에 받아 둔 컴포넌트 저장소에서
    python scripts/components.py ../GRiGO-components --pin origin/main 버전을 바꾸고 받기

받은 파일은 비공개라 커밋하지 않는다. 배포 기록은 공개되므로 계정 번호와 버킷 이름을 출력하지 않는다.
"""

import argparse
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "components.lock.json"
OUT = ROOT / ".components"
SUMS = "SHA256SUMS"
APPS = ["studio", "runtime-web"]  # 서버에서는 두 화면의 주소가 같아 studio에만 둔다
PHOTOS = "assets/image-set/images/"  # S3에서는 images/<사진 묶음>/에 따로 있다
PHOTO_LIST = "assets/image-set/assets.json"
PHOTO_META = "assets/image-set/metadata.json"
PHOTO_LICENSE = "Pixabay Content License (Free Commercial Use)"
RECEIPT = ROOT / ".local-data/component-release.json"
AI = ROOT / "workers/ai/sections/components"
WEB_FILE = re.compile(
    r"(?:site\.css|(?:page|start|lengths)\.js|review/(?:render|parts)\.js|"
    r"components/[\w-]+\.js|assets/[^/]+\.svg|graphics/glass-coin[a-z-]*\.png|photos/stock_[a-z0-9_]+\.webp)"
)
PRIVATE_MARKER = re.compile(
    rb"gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{50,}|(?:AKIA|ASIA)[A-Z0-9]{16}|"
    rb"sk-(?:proj-)?[A-Za-z0-9_-]{40,}|-----BEGIN (?:EC |RSA |OPENSSH )?PRIVATE KEY-----|"
    rb"sourceMappingURL=data:|GRiGO-components|workers/ai/sections/components"
)


def digest(data):
    return sha256(data).hexdigest()


def photo_digest(photos):
    return digest(json.dumps(photos, sort_keys=True, separators=(",", ":")).encode())


def s3_reader(commit, images):
    region = "ap-northeast-2"
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
    s3 = boto3.client("s3", region_name=region)
    bucket = f"grigo-{account}-components"

    def read(path):
        key = f"images/{images}/{path.removeprefix(PHOTOS)}" if path.startswith(PHOTOS) else f"releases/{commit}/{path}"
        return s3.get_object(Bucket=bucket, Key=key)["Body"].read()

    return read


def git(repo, *args):
    done = subprocess.run(["git", "-c", "core.autocrlf=false", "-C", str(repo), *args], capture_output=True, check=False)
    if done.returncode:
        raise SystemExit("컴포넌트 저장소에서 읽지 못했습니다: " + done.stderr.decode("utf8", "replace").strip())
    return done.stdout


def git_files(repo, commit):
    """그 커밋의 파일과, S3에 올릴 때(upload_s3.sh)와 같은 SHA256SUMS."""
    with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", "--format=tar", commit))) as tar:
        files = {m.name: tar.extractfile(m).read() for m in tar if m.isfile()}
    lines = [f"{digest(files[path])}  ./{path}\n" for path in sorted(files, key=str.encode)]
    return {**files, SUMS: "".join(lines).encode()}


def reviewed_photos(files, hashes, lock, review=None):
    """Apply approval before fetching images. Never copy private review records into the app."""
    assets = json.loads(files[PHOTO_LIST])["assets"]
    metadata = json.loads(files[PHOTO_META])["items"]
    sources = {"asset_stock_" + m["image_id"]: m for m in metadata}
    if (len(sources) != len(metadata) or len({a["id"] for a in assets}) != len(assets)
            or len({a["file"] for a in assets}) != len(assets)):
        raise SystemExit("Duplicate photo identity")
    candidates, traced = {}, set()
    for item in assets:
        if item["source"] != "pixabay":
            continue
        ident, path = item["id"], item["file"]
        meta = sources.get(ident)
        if (not re.fullmatch(r"asset_stock_[a-z0-9_]+", ident) or not path.endswith(".webp")
                or not meta or meta["relative_path"] != path or meta["source_type"] != "pixabay"
                or item.get("license") != PHOTO_LICENSE or meta.get("license") != PHOTO_LICENSE
                or PHOTOS + path not in hashes):
            raise SystemExit("Invalid photo metadata")
        value = hashes[PHOTOS + path]
        candidates[ident] = (path, value)
        if (meta.get("source_page_url") or "").startswith("https://pixabay.com/"):
            traced.add(value)

    # An identical file can share a source. A replacement at a held ID must
    # still be excluded even when the new file comes with its own source URL.
    if review:
        reviewed = json.loads((review / "catalog.json").read_bytes())["items"]
        on_hold = json.loads((review / "hold.json").read_bytes())["items"]
        held = {m["asset_id"] for m in on_hold}
        if len(held) != len(on_hold) or len({m["asset_id"] for m in reviewed}) != len(reviewed):
            raise SystemExit("Duplicate identity in private photo review")
        approved = {
            m["asset_id"]: (m["relative_path"], m["sha256"]) for m in reviewed
            if m["source_type"] == "pixabay" and (m.get("source_page_url") or "").startswith("https://pixabay.com/")
        }
        if (set(approved) & held or set(candidates) != set(approved) | held
                or any(candidates.get(i) != value for i, value in approved.items())):
            raise SystemExit("Private photo review does not match this release")
        withheld = {digest(f"{i}:{candidates[i][1]}".encode()) for i in held if candidates[i][1] in traced}
    else:
        withheld = set(lock["photos"]["withheld"])
    allowed = {
        i: (path, value) for i, (path, value) in candidates.items()
        if value in traced and digest(f"{i}:{value}".encode()) not in withheld
    }
    policy = {
        "count": len(allowed),
        "sha256": photo_digest(allowed),
        "withheld": sorted(withheld),
    }
    if review:
        if allowed != approved:
            raise SystemExit("Photo review and verified sources disagree")
        lock["photos"] = policy
    elif policy != lock["photos"]:
        raise SystemExit("Photo approval changed. Pin again with --photo-review")
    return {PHOTOS + path for path, _ in allowed.values()}


def download(read, lock, review=None):
    """파일을 받아 확인한다. 사진은 검토된 것만 받는다. 하나라도 다르면 아무것도 바꾸지 않는다."""
    sums = read(SUMS)
    # 줄 순서는 올린 컴퓨터의 언어 설정에 따라 달라서 경로순으로 맞춘 뒤 비교한다.
    if digest(b"".join(sorted(sums.splitlines(True), key=lambda line: line.split(b"  ", 1)[-1]))) != lock["sha256"]:
        raise SystemExit("SHA256SUMS가 components.lock.json과 다릅니다.")
    listed = [line.split("  ./", 1) for line in sums.decode().splitlines()]
    hashes = {path: value for value, path in listed}
    if len(hashes) != len(listed) or any(
        "\\" in path or ":" in path or any(part in {"", ".", ".."} for part in path.split("/"))
        for path in hashes
    ):
        raise SystemExit("Invalid component paths")

    def get(item):
        want, path = item
        data = read(path)
        if digest(data) != want:
            raise SystemExit("내용이 다른 파일이 있습니다: " + path)
        return path, data

    with ThreadPoolExecutor(10) as pool:
        files = list(pool.map(get, [x for x in listed if not x[1].startswith(PHOTOS)]))
        photos = reviewed_photos(dict(files), hashes, lock, review)
        files += pool.map(get, [x for x in listed if x[1] in photos])
    if OUT.exists():
        shutil.rmtree(OUT)
    for path, data in files:
        (OUT / path).parent.mkdir(parents=True, exist_ok=True)
        (OUT / path).write_bytes(data)
    return len(files)


def files_in(folder):
    if folder.is_symlink():
        raise SystemExit("Unexpected component or export link")
    for file in folder.rglob("*"):
        if file.is_symlink():
            raise SystemExit("Unexpected component or export link")
        if file.is_file():
            yield file.relative_to(folder).as_posix(), file


def record_release(lock, apps):
    """Keep the pre-build receipt outside the public directories."""
    if (AI / "catalog.json").read_bytes() != (OUT / "dist/catalog.json").read_bytes().replace(b"\r\n", b"\n"):
        raise SystemExit("AI catalog differs from the component release")
    inventory = json.loads((AI / "photos.json").read_bytes())
    photos = {item["id"]: item["file"] for item in inventory["assets"]}
    if any(not set(topic["assets"]) <= set(photos) for topic in inventory.get("topics", {}).values()):
        raise SystemExit("Unapproved photo in AI topic")
    web = {}
    for app in apps:
        files = {name: digest(file.read_bytes()) for name, file in files_in(ROOT / "apps" / app / "public/sections")}
        required = {"site.css", "start.js", "page.js", "lengths.js", "review/render.js", "review/parts.js"}
        if not required.issubset(files) or any(not WEB_FILE.fullmatch(name) for name in files):
            raise SystemExit("Unexpected renderer file")
        actual = {
            ident: (path, files.get("photos/" + ident.removeprefix("asset_") + ".webp"))
            for ident, path in photos.items()
        }
        if (len(photos) != lock["photos"]["count"]
                or sum(name.startswith("photos/") for name in files) != len(photos)
                or photo_digest(actual) != lock["photos"]["sha256"]):
            raise SystemExit("AI and public photos differ from approval")
        if web and files != web[APPS[0]]:
            raise SystemExit("Renderer versions differ")
        web[app] = files
    ai = {name: digest(file.read_bytes()) for name, file in files_in(AI)}
    RECEIPT.parent.mkdir(exist_ok=True)
    RECEIPT.write_text(json.dumps({"lock": lock, "ai": ai, "web": web}), encoding="utf8")


def check_export():
    """Compare the final static files after export and any legacy asset copy."""
    receipt = json.loads(RECEIPT.read_bytes())
    if receipt["lock"] != json.loads(LOCK.read_bytes()):
        raise SystemExit("Component lock changed after generation")
    ai = {name: digest(file.read_bytes()) for name, file in files_in(AI) if "__pycache__" not in file.parts}
    if not ai or ai != receipt["ai"]:
        raise SystemExit("AI files changed after generation")
    private = set(ai.values())
    for name, file in files_in(OUT):
        if name.endswith((".py", ".md", ".json")):
            private.add(digest(file.read_bytes()))
    for app in APPS:
        export = ROOT / "apps" / app / "out"
        if not (export / "index.html").is_file():
            raise SystemExit("Missing application export")
        actual = {}
        for name, file in files_in(export):
            data = file.read_bytes()
            value = digest(data)
            if (value in private or name.endswith((".map", ".py", ".pyc", ".md"))
                    or any(part.startswith((".env", ".git", ".components")) for part in name.split("/"))
                    or (file.suffix not in {".webp", ".png", ".jpg", ".ico"} and PRIVATE_MARKER.search(data))):
                label = PRIVATE_MARKER.sub(b"[redacted]", name.encode()).decode()
                raise SystemExit(f"Private or unexpected content in public export: {app}/{label!r}")
            if name.startswith("sections/"):
                actual[name.removeprefix("sections/")] = value
        # EC2 serves /sections from Studio for both applications.
        if actual != receipt["web"].get(app, {}):
            raise SystemExit(f"Public sections differ from the approved renderer: {app}")
    print(f"Component export matches the pinned release ({receipt['lock']['photos']['count']} reviewed photos)")


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", nargs="?")
    parser.add_argument("--s3", action="store_true")
    parser.add_argument("--check-export", action="store_true", help="Verify generated AI files and both public exports")
    parser.add_argument("--pin", metavar="REF")
    parser.add_argument("--photo-review", type=Path, help="Private review directory when approving a new photo set")
    args = parser.parse_args(argv)
    if args.check_export:
        if any((args.repo, args.s3, args.pin, args.photo_review)):
            parser.error("--check-export runs separately after the frontend build")
        return check_export()
    if bool(args.repo) == args.s3 or (args.pin and args.s3):
        parser.error("--s3와 컴포넌트 저장소 폴더 가운데 하나만 적어 주세요.")
    if args.photo_review and not args.pin:
        parser.error("--photo-review requires --pin")

    if args.pin:
        commit = git(args.repo, "rev-parse", "--verify", args.pin + "^{commit}").decode().strip()
        files = git_files(args.repo, commit)
        images = git(args.repo, "rev-parse", f"{commit}:{PHOTOS.rstrip('/')}").decode().strip()
        lock = {"commit": commit, "sha256": digest(files[SUMS]), "images": images}
        if not args.photo_review:
            lock["photos"] = json.loads(LOCK.read_bytes()).get("photos")
    else:
        lock = json.loads(LOCK.read_text(encoding="utf8"))
        files = None if args.s3 else git_files(args.repo, lock["commit"])
    if not args.photo_review and not lock.get("photos"):
        raise SystemExit("Pin a reviewed photo set with --photo-review")
    try:
        read = s3_reader(lock["commit"], lock["images"]) if args.s3 else files.__getitem__
        count = download(read, lock, args.photo_review)
    except ClientError as error:  # 원문에는 계정 번호와 버킷 이름이 있다
        raise SystemExit("S3에서 받지 못했습니다: " + error.response["Error"]["Code"]) from None
    except BotoCoreError as error:
        raise SystemExit("S3에서 받지 못했습니다: " + type(error).__name__) from None
    print(f"컴포넌트 {lock['commit'][:7]}: 파일 {count}개", flush=True)
    apps = APPS[:1] if args.s3 else APPS
    if subprocess.run(["node", str(ROOT / "scripts/sync-components.mjs"), str(OUT), *apps], check=False).returncode:
        raise SystemExit("받은 컴포넌트에서 필요한 파일을 만들지 못했습니다.")
    record_release(lock, apps)
    if args.pin:
        LOCK.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf8", newline="\n")


if __name__ == "__main__":
    main(sys.argv[1:])
