"""Keep the optional staging gateway and both exported applications on one revision."""

import argparse
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

ORIGIN = "https://staging.grigo.site"


def source_revision(root):
    expected = os.getenv("GRIGO_STAGE_SHA", "")
    if not re.fullmatch("[0-9a-f]{40}", expected):
        raise RuntimeError("Staging requires the full approved revision")

    # The isolated release is a clean checkout. The production tarball uses
    # the existing deploy.sh and never needs Git or a staging variable.
    def git(*args):
        result = subprocess.run(
            ["git", "-C", str(root), *args], check=False, capture_output=True, timeout=20,
        )
        if result.returncode:
            raise RuntimeError("Cannot verify the staging checkout")
        return result.stdout.strip()

    if (git("rev-parse", "HEAD") != expected.encode()
            or git("status", "--porcelain", "--untracked-files=normal")):
        raise RuntimeError("Staging checkout differs from the approved revision")
    return expected


def check_exports(root, *, seal=False):
    sha = source_revision(root)
    paths = [root / "apps" / app / "out" for app in ("studio", "runtime-web")]
    for path in paths:
        if f'data-grigo-stage="{sha}"'.encode() not in (path / "index.html").read_bytes():
            raise RuntimeError("Staging application revision mismatch")
    for path in paths:
        marker = path / "release.txt"
        if seal:
            marker.write_text(f"{sha} staging\n", encoding="ascii")
        elif marker.read_text(encoding="ascii").split() != [sha, "staging"]:
            raise RuntimeError("Staging release marker mismatch")
    return sha


def revision(root, origin):
    if origin != ORIGIN:
        if os.getenv("GRIGO_STAGE_SHA") or (urlsplit(origin).hostname or "").rstrip(".") == "staging.grigo.site":
            raise RuntimeError("Staging revision requires the staging origin")
        return None
    if os.getenv("GRIGO_FORMS_API_ORIGIN", ORIGIN) != ORIGIN:
        raise RuntimeError("Staging needs a same-origin forms API")
    return check_exports(root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seal", action="store_true", help="Check both exports and write release markers")
    args = parser.parse_args()
    if os.getenv("GRIGO_CONTROL_ORIGIN") != ORIGIN:
        raise SystemExit("Only the staging checkout can be marked")
    checkout = Path(__file__).resolve().parents[2]
    if args.seal:
        check_exports(checkout, seal=True)
    else:
        source_revision(checkout)
