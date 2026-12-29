"""components.lock.json에 적힌 버전의 컴포넌트를 받아 AI와 화면이 쓸 파일을 만든다.

    python scripts/components.py --s3                                  서버: 비공개 S3에서
    python scripts/components.py ../GRiGO-components                   내 컴퓨터: 옆에 받아 둔 컴포넌트 저장소에서
    python scripts/components.py ../GRiGO-components --pin origin/main 버전을 바꾸고 받기

받은 파일은 비공개라 커밋하지 않는다. 배포 기록은 공개되므로 계정 번호와 버킷 이름을 출력하지 않는다.
"""

import argparse
import io
import json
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


def digest(data):
    return sha256(data).hexdigest()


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


def download(read, expected):
    """파일을 받아 확인한다. 사진은 Pixabay 것만 받는다. 하나라도 다르면 아무것도 바꾸지 않는다."""
    sums = read(SUMS)
    # 줄 순서는 올린 컴퓨터의 언어 설정에 따라 달라서 경로순으로 맞춘 뒤 비교한다.
    if digest(b"".join(sorted(sums.splitlines(True), key=lambda line: line.split(b"  ", 1)[-1]))) != expected:
        raise SystemExit("SHA256SUMS가 components.lock.json과 다릅니다.")
    listed = [line.split("  ./", 1) for line in sums.decode().splitlines()]

    def get(item):
        want, path = item
        data = read(path)
        if digest(data) != want:
            raise SystemExit("내용이 다른 파일이 있습니다: " + path)
        return path, data

    with ThreadPoolExecutor(10) as pool:
        files = list(pool.map(get, [x for x in listed if not x[1].startswith(PHOTOS)]))
        photos = {PHOTOS + a["file"] for a in json.loads(dict(files)[PHOTO_LIST])["assets"] if a["source"] == "pixabay"}
        files += pool.map(get, [x for x in listed if x[1] in photos])
    shutil.rmtree(OUT, ignore_errors=True)
    for path, data in files:
        (OUT / path).parent.mkdir(parents=True, exist_ok=True)
        (OUT / path).write_bytes(data)
    return len(files)


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", nargs="?")
    parser.add_argument("--s3", action="store_true")
    parser.add_argument("--pin", metavar="REF")
    args = parser.parse_args(argv)
    if bool(args.repo) == args.s3 or (args.pin and args.s3):
        parser.error("--s3와 컴포넌트 저장소 폴더 가운데 하나만 적어 주세요.")

    if args.pin:
        commit = git(args.repo, "rev-parse", "--verify", args.pin + "^{commit}").decode().strip()
        files = git_files(args.repo, commit)
        images = git(args.repo, "rev-parse", f"{commit}:{PHOTOS.rstrip('/')}").decode().strip()
        lock = {"commit": commit, "sha256": digest(files[SUMS]), "images": images}
        LOCK.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf8", newline="\n")
    else:
        lock = json.loads(LOCK.read_text(encoding="utf8"))
        files = None if args.s3 else git_files(args.repo, lock["commit"])
    try:
        read = s3_reader(lock["commit"], lock["images"]) if args.s3 else files.__getitem__
        count = download(read, lock["sha256"])
    except ClientError as error:  # 원문에는 계정 번호와 버킷 이름이 있다
        raise SystemExit("S3에서 받지 못했습니다: " + error.response["Error"]["Code"]) from None
    except BotoCoreError as error:
        raise SystemExit("S3에서 받지 못했습니다: " + type(error).__name__) from None
    print(f"컴포넌트 {lock['commit'][:7]}: 파일 {count}개", flush=True)
    if subprocess.run(["node", str(ROOT / "scripts/sync-components.mjs"), str(OUT), *APPS[: 1 if args.s3 else 2]], check=False).returncode:
        raise SystemExit("받은 컴포넌트에서 필요한 파일을 만들지 못했습니다.")


if __name__ == "__main__":
    main(sys.argv[1:])
