"""Build or recheck the anonymous Studio entry locally. No cloud API calls."""

import argparse
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
REVIEW = HERE / ".review"
ORIGIN = re.compile(r"https://d[a-z0-9]{6,50}\.cloudfront\.net")
REVISION = re.compile("[0-9a-f]{40}")
ASSET = re.compile(
    r"_next/static/(?:css/[a-f0-9]+\.css|chunks/(?:app/(?:page|layout|error|global-error)-|"
    r"[a-zA-Z0-9-]+[.-])[a-f0-9]+\.js)|apple-icon\.png|icon\.svg|favicon\.ico|grigo-chatbot-icon\.png"
)
FONT = "https://cdn.jsdelivr.net/npm/pretendard@1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css"
FORBIDDEN = re.compile(
    rb"-----BEGIN [A-Z ]*PRIVATE KEY|(?:AKIA|ASIA)[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9]{35,}"
    rb"|github_pat_[A-Za-z0-9_]{50,}|sourceMappingURL=|https?://(?:[a-z0-9-]+\.)*grigo\.site\b"
    rb"|https?://(?:127\.0\.0\.1|localhost):(?:8000|8001|3000|3001)\b",
    re.IGNORECASE,
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(value).hexdigest()


class Entry(HTMLParser):
    """Collect dependencies actually linked by the exported home page."""

    def __init__(self):
        super().__init__()
        self.paths = set()
        self.scripts = set()
        self.inline = False

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        if tag == "script":
            self.inline = "src" not in props
        if tag not in ("script", "link", "img"):
            return
        url = props.get("href" if tag == "link" else "src")
        stylesheet = props.get("rel") == "stylesheet" or (props.get("rel") == "preload" and props.get("as") == "style")
        if not url or (tag == "link" and stylesheet and url == FONT):
            return  # The external font is blocked by the target's CSP.
        path = urlsplit(url).path.removeprefix("/")
        require(url.startswith("/" + path) and ASSET.fullmatch(path), "Unexpected Studio dependency")
        self.paths.add(path)

    def handle_data(self, data):
        if self.inline:
            encoded = base64.b64encode(hashlib.sha256(data.encode()).digest())
            self.scripts.add(encoded.decode("ascii"))

    def handle_endtag(self, tag):
        if tag == "script":
            self.inline = False


def read(root, name):
    path = root / name
    require(path.resolve(strict=True) == path and path.is_file(), "Linked or missing asset")
    data = path.read_bytes()
    require(0 < len(data) <= 4_000_000 and not FORBIDDEN.search(data), "Asset failed exposure review")
    return data


def bundle(root, sha, origin):
    require(REVISION.fullmatch(sha) and ORIGIN.fullmatch(origin), "Invalid revision or target")
    html = read(root, "index.html")
    text = html.decode("utf-8")
    require("<title>GRiGO</title>" in text and "어떤 홈페이지를 만들고 싶으세요?" in text, "Missing Studio entry")
    entry = Entry()
    entry.feed(text)
    entry.close()
    require(entry.scripts and any(p.startswith("_next/static/chunks/app/page-") for p in entry.paths),
            "Missing Studio hydration")
    # SupportChat mounts after hydration, so its image isn't present in index.html.
    entry.paths.add("grigo-chatbot-icon.png")
    assets = {path: read(root, path) for path in sorted(entry.paths)}
    require(any(origin.encode() in b for p, b in assets.items() if p.endswith(".js")), "Wrong build origin")
    assets.update({"index.html": html, "release.txt": (sha + "\n").encode(), "v1/auth/me": b"{}"})
    require(sum(map(len, assets.values())) <= 12_000_000 and len(assets) <= 70, "Unexpected export size")
    manifest = {
        "sha": sha, "origin": origin, "scripts": sorted(entry.scripts),
        "files": {key: digest(data) for key, data in assets.items()},
    }
    return assets, json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("ascii")


def build(sha, origin, temp, offline):
    # Export only the reviewed, committed sources. Ignore untracked .env files,
    # prior builds, private renderer assets, and caller-provided API settings.
    commit = subprocess.run(["git", "rev-parse", "--verify", sha + "^{commit}"], check=True,
                            cwd=ROOT, stdout=subprocess.PIPE, timeout=15).stdout.strip()
    require(commit == sha.encode("ascii"), "Expected a commit, not a tag or tree")
    archive = subprocess.run([
        "git", "archive", "--format=tar", sha, "package.json", "package-lock.json",
        "apps/studio", "apps/runtime-web/package.json", "packages/renderer", "fixtures/demo.json",
    ], check=True, cwd=ROOT, stdout=subprocess.PIPE, timeout=60).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        for member in source:
            require((member.isfile() or member.isdir()) and not member.name.startswith("apps/studio/public/sections/")
                    and not Path(member.name).name.startswith(".env"), "Unexpected build input")
            source.extract(member, temp, filter="data")
    allowed = ("PATH", "HOME", "USERPROFILE", "TEMP", "TMP", "SYSTEMROOT", "APPDATA", "LOCALAPPDATA", "COMSPEC")
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    env.update({
        "NEXT_TELEMETRY_DISABLED": "1", "NEXT_PUBLIC_OFFLINE": "0", "NEXT_PUBLIC_ENABLE_NAVER": "0",
        "NEXT_PUBLIC_FOUNDER_AUTH_MODE": "oauth", "NEXT_PUBLIC_AUTH_MODE": "oauth",
        "NEXT_PUBLIC_CONTROL_API": origin, "NEXT_PUBLIC_RUNTIME_API": origin,
        "NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN": origin, "NEXT_PUBLIC_DOMAIN_PUBLISH": "0",
        "NEXT_PUBLIC_STATIC_PUBLISH": "0", "NEXT_PUBLIC_TRIAL_DOMAINS": "0",
    })
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    require(npm, "npm required")
    install = ["ci", "--ignore-scripts", "--no-audit", "--no-fund"]
    if offline:
        env["NPM_CONFIG_OFFLINE"] = "true"
        install.append("--offline")
    for args in (install, ["run", "build", "-w", "@grigo/studio"]):
        subprocess.run([npm, *args], check=True, cwd=temp, env=env, timeout=600)
    return bundle(temp / "apps/studio/out", sha, origin)


def check(destination, sha, origin):
    root = destination / "files"
    assets, manifest = bundle(root, sha, origin)
    require({p.relative_to(root).as_posix() for p in root.rglob("*") if not p.is_dir()} == assets.keys(),
            "Unexpected review file")
    require(all(read(root, path) == value for path, value in assets.items())
            and read(destination, "manifest.json") == manifest, "Review changed")
    return len(assets), digest(manifest)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--sha", required=True, help="Approved full commit")
    cli.add_argument("--origin", required=True, help="Exact target_origin output")
    cli.add_argument("--offline", action="store_true", help="Use the local npm cache only")
    cli.add_argument("--check", action="store_true", help="Recheck the previously built local files")
    args = cli.parse_args()
    require(REVISION.fullmatch(args.sha) and ORIGIN.fullmatch(args.origin), "Invalid revision or target")
    require(REVIEW.resolve() == REVIEW, "Linked review directory")
    destination = REVIEW / args.sha
    if not args.check:
        require(not destination.exists(), "Review already exists. Use --check or a fresh checkout.")
        REVIEW.mkdir(exist_ok=True)
        # A long Windows checkout can exceed MAX_PATH inside npm's dependency
        # tree. Keep the private transient build short; export only reviewed files.
        with tempfile.TemporaryDirectory(prefix="grigo-e2e-") as fresh:
            # Normalize only the OS-provided root, before any build files exist.
            # read() must keep rejecting links inside the export.
            assets, manifest = build(args.sha, args.origin, Path(fresh).resolve(strict=True), args.offline)
        destination.mkdir()
        for name, value in assets.items():
            path = destination / "files" / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(value)
        (destination / "manifest.json").write_bytes(manifest)
    count, checksum = check(destination, args.sha, args.origin)
    print(f"Anonymous Studio only | files={count} | release_sha={args.sha} | manifest_sha256={checksum}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError, tarfile.TarError) as exc:
        if isinstance(exc, ValueError):
            raise SystemExit(str(exc)) from None
        kind = type(exc).__name__
        code = getattr(exc, "winerror", None) or getattr(exc, "errno", None) or getattr(exc, "returncode", None)
        raise SystemExit(f"Studio preparation failed ({kind}, code={code})") from None
