"""The page checker service is opt-in and must never decide whether a deploy succeeds."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

EC2 = Path(__file__).resolve().parents[1] / "infra/ec2"
REV = "a" * 40
MESSAGE = "Page checker is not running. On the server: journalctl -u grigo-check@8011"

# One script stands in for every server command. Each call is logged, unit state is kept in files.
STUB = r"""#!/bin/bash
name=${0##*/}; last=${*: -1}
echo "$name $*" >> "$ROOT/log"
case $name in
  nginx) if [ "$1" = -T ]; then cat "$ROOT/etc/nginx/site.conf"; fi ;;
  install)
    args=(); while [ $# -gt 0 ]; do if [ "$1" = -o ]; then shift; else args+=("$1"); fi; shift; done
    exec /usr/bin/install "${args[@]}" ;;
  rm) exec /usr/bin/rm "$@" ;;
  runuser)
    if [ "$1" = -l ]; then  # the build
      cd "$ROOT/opt/grigo/8011" || exit 1
      mkdir -p apps/{studio,runtime-web}/out/_next/static infra
      cp -R "$ROOT/units" infra/ec2
    fi ;;
  curl)
    path=${last#*://*/}; path=/${path%%\?*}; at=https%3A%2F%2Fgrigo.site
    case $last in
      */release.txt)
        if [ "$FAIL" = public ]; then exit 22; fi
        cat "$ROOT/opt/grigo/$(grep -oE '80(10|11)' "$ROOT/etc/nginx/site.conf")/apps/studio/out/release.txt" ;;
      */cognito/start) echo "307 https://x.auth.y.amazoncognito.com/oauth2/authorize?a=1&redirect_uri=$at%2Fv1%2Fadmin%2Fcognito%2Fcallback&b=1" ;;
      *_root=1) path=${path%/start}; echo "307 https://login.example/?redirect_uri=$at${path//\//%2F}%2Fcallback" ;;
      */start) echo "307 https://grigo.site$path?_root=1" ;;
      *) if [ "$FAIL" = local ]; then exit 22; fi ;;
    esac ;;
  systemctl)
    case "$*" in *able*grigo-check@*) echo NOISE; echo NOISE >&2 ;; esac
    unit="$ROOT/etc/systemd/system/${last%@*}@.service"
    # PartOf: stopping the web release stops its checker first.
    case "$1 $last" in stop\ grigo-web@*|disable\ grigo-web@*) [ "$FAIL" = stuck ] || /usr/bin/rm -f "$ROOT/active/grigo-check@${last#*@}" ;; esac
    case $1 in
      show) echo "$ROOT/opt/grigo/${last#*@}" ;;
      is-active) test -e "$ROOT/active/$last" ;;
      stop) /usr/bin/rm -f "$ROOT/active/$last" ;;
      enable)
        test -e "$unit" || exit 1
        touch "$ROOT/enabled/$last"
        if [[ $FAIL = checker && $last = grigo-check@* ]]; then exit 1; fi
        if [[ $FAIL != crash || $last != grigo-check@* ]]; then touch "$ROOT/active/$last"; fi ;;
      disable)
        test -e "$unit" || exit 1
        /usr/bin/rm -f "$ROOT/enabled/$last"
        if [[ $FAIL != stuck || $last != grigo-check@8011 ]]; then /usr/bin/rm -f "$ROOT/active/$last"; fi ;;
    esac ;;
esac
"""


def read(path):
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def test_unit():
    unit = read(EC2 / "grigo-check@.service")
    lines = unit.splitlines()
    for line in (
        "ConditionPathExists=/etc/grigo/enable-checks",
        "PartOf=grigo-web@%i.service",
        "Conflicts=grigo-check@8010.service grigo-check@8011.service",
        "After=grigo-check@8010.service",
        "User=ssm-user",
        "ExecStartPre=/usr/bin/env node infra/ec2/check-browser.mjs",
        "KillSignal=SIGINT",
        "OOMPolicy=continue",
    ):
        assert line in lines
    assert [x for x in lines if x.startswith("EnvironmentFile=")] == [
        "EnvironmentFile=/etc/grigo/alpha.env", "EnvironmentFile=/etc/grigo/enable-checks",
    ]
    web = read(EC2 / "grigo-web@.service")
    python = r"PYTHONPATH=\S+ \S+/python"
    assert re.search(python, unit)[0] == re.search(python, web)[0]
    # The gateway copies its own origin to this name, the checker has no gateway.
    origin = re.search(r"GRIGO_CONTROL_ORIGIN=(\S+)", web)[1]
    assert f"ExecStart=/usr/bin/env GRIGO_PUBLIC_ORIGIN={origin} PYTHONPATH=" in unit
    assert unit.count("-m workers.checks.main --loop") == 1


def test_browser_probe_launches_like_the_checker():
    launch = r"chromium\.launch\(\{.*?\}\)"
    probe, checker = (
        re.search(launch, read(path), re.DOTALL)[0]
        for path in (EC2 / "check-browser.mjs", EC2.parents[1] / "workers/checks/browser.mjs")
    )
    assert probe == checker


@pytest.fixture
def deploy(tmp_path):
    """Run the real deploy.sh from 8010 to 8011 with its server paths moved into tmp_path."""
    if not sys.platform.startswith("linux") or not shutil.which("bash"):
        pytest.skip("Linux bash required")
    for folder in ("bin", "units", "active", "enabled", "run", "etc/nginx", "etc/grigo",
                   "etc/systemd/system", "opt/grigo/8010", "opt/grigo/8011"):
        (tmp_path / folder).mkdir(parents=True)
    for name in ("nginx", "systemctl", "curl", "runuser", "systemd-run", "ss", "flock",
                 "install", "chown", "rm", "sleep"):
        (tmp_path / "bin" / name).write_text(STUB, newline="\n")
        (tmp_path / "bin" / name).chmod(0o755)
    for unit in ("grigo-web@.service", "grigo-check@.service"):
        (tmp_path / "units" / unit).write_text(read(EC2 / unit))
    system = tmp_path / "etc/systemd/system"
    (system / "grigo-web@.service").touch()
    (tmp_path / "active/grigo-web@8010").touch()
    (tmp_path / "etc/nginx/site.conf").write_text("proxy_pass http://127.0.0.1:8010;\n")
    script = re.sub(r"/(?=etc/|opt/grigo|run/|var/www)", f"{tmp_path}/", read(EC2 / "deploy.sh"))
    (tmp_path / "deploy.sh").write_text(script)

    def run(*, switch=False, checkers=(), fail=""):
        if switch:
            (tmp_path / "etc/grigo/enable-checks").touch()
        for port in checkers:
            (system / "grigo-check@.service").touch()
            for state in ("active", "enabled"):
                (tmp_path / state / f"grigo-check@{port}").touch()
        done = subprocess.run(
            ["bash", str(tmp_path / "deploy.sh"), REV], capture_output=True, text=True, timeout=60, check=False,
            env={"PATH": f"{tmp_path}/bin:/usr/bin:/bin", "ROOT": str(tmp_path), "FAIL": fail, "HOME": os.environ["HOME"]},
        )
        done.log = (tmp_path / "log").read_text().splitlines()
        done.active, done.enabled = (
            sorted(p.name for p in (tmp_path / state).iterdir()) for state in ("active", "enabled")
        )
        assert "NOISE" not in done.stdout + done.stderr
        return done

    run.root = tmp_path
    return run


@pytest.mark.parametrize("checkers", [(), ("8010",)])
def test_switch_off_leaves_the_checker_off(deploy, checkers):
    done = deploy(checkers=checkers)
    assert (done.returncode, done.stdout) == (0, f"DEPLOYED {REV} on 8011\n"), done.stderr
    assert done.active == done.enabled == ["grigo-web@8011"]
    assert (deploy.root / "etc/systemd/system/grigo-check@.service").exists() == bool(checkers)


@pytest.mark.parametrize("rds", [False, True])
def test_checker_moves_only_after_the_release_is_public(deploy, rds):
    system = deploy.root / "etc/systemd/system"
    if rds:
        (system / "grigo-web@.service.d").mkdir()
        (system / "grigo-web@.service.d/90-rds-required.conf").touch()
    done = deploy(switch=True, checkers=("8010",))
    assert (done.returncode, done.stdout) == (0, f"DEPLOYED {REV} on 8011\n"), done.stderr
    assert done.active == done.enabled == ["grigo-check@8011", "grigo-web@8011"]
    order = [done.log.index(call) for call in (
        "curl -fsS --max-time 10 https://grigo.site/release.txt",
        "systemctl disable --now grigo-check@8010",
        "systemctl enable --now grigo-check@8011",
        "systemctl disable --now grigo-web@8010",
    )]
    assert order == sorted(order)
    assert read(system / "grigo-check@.service") == read(EC2 / "grigo-check@.service")
    assert not (system / "grigo-check@.service.d").exists()


@pytest.mark.parametrize("fail", ["local", "public"])
def test_failed_deploy_keeps_the_old_checker(deploy, fail):
    done = deploy(switch=True, checkers=("8010",), fail=fail)
    assert done.returncode == 1 and "Deploy failed, keeping grigo-web@8010" in done.stdout
    assert done.active == ["grigo-check@8010", "grigo-web@8010"]
    assert done.enabled == ["grigo-check@8010"]
    assert not [x for x in done.log if "grigo-check@8010" in x]


@pytest.mark.parametrize("fail", ["checker", "crash"])
def test_checker_failure_does_not_fail_the_deploy(deploy, fail):
    done = deploy(switch=True, checkers=("8010",), fail=fail)
    assert (done.returncode, done.stdout) == (0, f"{MESSAGE}\nDEPLOYED {REV} on 8011\n"), done.stderr
    assert done.active == ["grigo-web@8011"]


@pytest.mark.parametrize("fail", ["", "stuck"])
def test_leftover_checker_stops_before_its_folder_is_replaced(deploy, fail):
    kept = deploy.root / "opt/grigo/8011/kept"
    kept.touch()
    done = deploy(checkers=("8011",), fail=fail)
    removed = f"rm -rf {deploy.root}/opt/grigo/8011"
    if fail:
        assert done.returncode == 1 and kept.exists() and removed not in done.log
        assert "grigo-web@8010" in done.active
    else:
        assert done.returncode == 0 and not kept.exists()
        assert done.log.index("systemctl disable --now grigo-check@8011") < done.log.index(removed)
        assert done.active == ["grigo-web@8011"]


def test_checker_left_by_a_killed_deploy_moves_to_the_live_release(deploy):
    shutil.copytree(deploy.root / "units", deploy.root / "opt/grigo/8010/infra/ec2")
    done = deploy(switch=True, checkers=("8011",), fail="local")
    assert done.returncode == 1
    assert done.active == ["grigo-check@8010", "grigo-web@8010"]
    assert done.enabled == ["grigo-check@8010"]
