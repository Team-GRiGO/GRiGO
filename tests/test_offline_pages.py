"""EC2 offline documents are opt-in and must never replace API responses."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

EC2 = Path(__file__).resolve().parents[1] / "infra/ec2"


def test_nginx_is_scoped_to_the_document_routes():
    snippet = (EC2 / "nginx/offline-pages.inc").read_text(encoding="utf-8")
    assert [line for line in snippet.splitlines() if line.startswith("location ")] == [
        "location = / {",
        "location = /class {",
        "location = /class/ {",
        "location = /class/index.html {",
        "location = /__grigo_unavailable.html {",
    ]
    assert snippet.count("include /etc/nginx/grigo/origin.inc;") == 4
    assert snippet.count("error_page 502 503 504 /__grigo_unavailable.html;") == 4
    assert "internal;" in snippet
    assert "add_header Cache-Control no-store always;" in snippet


def test_deploy_only_switches_offline_documents_after_public_probe():
    deploy = (EC2 / "deploy.sh").read_text(encoding="utf-8")
    opt_in = deploy.index("# configuration file /etc/nginx/grigo/offline-pages.inc:")
    stage = deploy.index('install -m 644 "$page" "$offline_root/$offline_slot/$app.html"')
    switch = deploy.index('point_nginx "$old" "$new"')
    healthy = deploy.index('[ "$live" = "$rev $new" ]')
    enable = deploy.index('if [[ -n "$offline_slot" ]]')
    commit = deploy.index('mv -Tf "$offline_root/next" "$offline_root/current"')
    assert opt_in < stage < switch < healthy < enable < commit < deploy.rindex("trap - ERR")


@pytest.mark.skipif(not sys.platform.startswith("linux") or not shutil.which("nginx"), reason="Linux nginx required")
def test_nginx_offline_responses():
    subprocess.run([sys.executable, str(EC2 / "nginx/check.py")], check=True, timeout=30)
