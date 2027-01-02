#!/usr/bin/env bash
# Blue-green release on the EC2 host, run as root by GitHub Actions through SSM.
# Usage: deploy.sh <commit sha>
# GitHub Actions shows stdout in a public log: print no server or build logs there.
# Quick manual rollback, for example from 8011 back to the release kept on 8010:
#   test -s /etc/systemd/system/grigo-web@.service.prev || exit 1
#   install -m 644 /etc/systemd/system/grigo-web@.service.prev /etc/systemd/system/grigo-web@.service
#   systemctl daemon-reload
#   systemctl enable --now grigo-web@8010 && curl -fsS --retry 15 --retry-connrefused 127.0.0.1:8010 -o /dev/null
#   grep -rl 127.0.0.1:8011 /etc/nginx | xargs sed -i s/127.0.0.1:8011/127.0.0.1:8010/ && nginx -t && nginx -s reload
#   sleep 5 && systemctl disable --now grigo-web@8011
#   systemctl disable --now grigo-check@8011  # Otherwise a reboot starts it again.
#   test -e /etc/grigo/enable-checks && install -m 644 /opt/grigo/8010/infra/ec2/grigo-check@.service /etc/systemd/system/ && systemctl daemon-reload && systemctl enable --now grigo-check@8010
# A release without that file is older than the page checker, which then stays off.
# After the very first deploy the old release is grigo-web-alpha, not grigo-web@8010.
set -Eeuo pipefail
rev=$1
[[ $rev =~ ^[0-9a-f]{40}$ ]]
origin=https://grigo.site
naver=0
if [[ -f /etc/grigo/enable-naver ]]; then naver=1; fi
exec 9>/run/grigo-deploy.lock
flock -n 9 || { echo "Another deploy is running"; exit 1; }

# The port nginx uses now is live. The other one is free for the new release.
nginx -t 2>/dev/null
# A killed deploy can leave an edited but unloaded config. Load it before trusting it.
nginx -s reload
sleep 2
case $(nginx -T 2>/dev/null | grep -v '^\s*#' | grep -oE '127\.0\.0\.1:80(10|11)\b' | sort -u) in
  127.0.0.1:8010) old=8010 new=8011 ;;
  127.0.0.1:8011) old=8011 new=8010 ;;
  *) echo "nginx must proxy to exactly one of 127.0.0.1:8010 or 127.0.0.1:8011"; exit 1 ;;
esac
old_unit=grigo-web@$old
# The first automatic release replaces the hand-started service.
systemctl is-active -q "$old_unit" || old_unit=grigo-web-alpha
old_dir=$(systemctl show "$old_unit" -p WorkingDirectory --value)
dir=/opt/grigo/$new
unit_file=/etc/systemd/system/grigo-web@.service
rds_marker="$unit_file.d/90-rds-required.conf"
check_storage=sqlite
if [[ -e "$rds_marker" || -L "$rds_marker" ]]; then check_storage=rds; fi

check_saved_pages() {
  # Only systemd reads these files. Pin the choice for the whole deploy;
  # the checker independently verifies the drop-in before and after the read.
  local -a settings=(-p EnvironmentFile=/etc/grigo/alpha.env)
  if [[ "$check_storage" = rds ]]; then
    settings+=(-p EnvironmentFile=/etc/grigo/rds.env)
  fi
  if ! systemd-run --quiet --wait --collect --uid=ssm-user --working-directory="$dir" \
    "${settings[@]}" -p UMask=0077 -p NoNewPrivileges=yes \
    /usr/bin/env GRIGO_PREFLIGHT_STORAGE="$check_storage" \
    /bin/bash -c 'exec .venv/bin/python -E -s -m scripts.check_saved_components >>export-check.log 2>&1' \
    >/dev/null 2>&1; then
    echo "Saved page check failed. See $dir/export-check.log on the server."
    return 1
  fi
}

point_nginx() {
  # A failed preflight must never prevent restoration of the previous port.
  if [ "$2" = "$new" ]; then check_saved_pages; fi
  # No match is normal when a rollback starts before the switch.
  { grep -rlE "127\.0\.0\.1:$1\b" /etc/nginx || true; } | xargs -r sed -i -E "s/127\.0\.0\.1:$1\b/127.0.0.1:$2/g"
  nginx -t 2>/dev/null
  nginx -s reload
}
rollback() {
  trap - ERR
  echo "Deploy failed, keeping $old_unit"
  echo "On the server: journalctl -u grigo-web@$new"
  # Both ports share this file. The old release must restart with its own version.
  if [ -f "$unit_file.prev" ]; then
    mv "$unit_file.prev" "$unit_file" && systemctl daemon-reload || true
  fi
  point_nginx "$new" "$old"
  sleep 5  # Old nginx workers may still use the new port.
  systemctl disable --now "grigo-web@$new" || true
  exit 1
}

move_checker() {  # from one port to another
  systemctl disable --now "grigo-check@$1" || true  # No unit if the checker was never on.
  [ -e /etc/grigo/enable-checks ] || return 0
  # Joined with && because set -e is off inside a function called with ||.
  install -m 644 "/opt/grigo/$2/infra/ec2/grigo-check@.service" /etc/systemd/system/grigo-check@.service &&
    systemctl daemon-reload &&
    systemctl enable --now "grigo-check@$2" &&
    sleep 5 &&
    systemctl is-active -q "grigo-check@$2"
}

# nginx already uses 8011, so an alpha still on 8010 is left over from a killed first deploy.
if [ "$new" = 8010 ]; then systemctl disable --now grigo-web-alpha 2>/dev/null || true; fi
# A deploy killed after the switch leaves the checker on the port that is free now. Give it to the live release.
# First, because stopping the web also stops its checker.
if systemctl is-active -q "grigo-check@$new"; then move_checker "$new" "$old" >/dev/null 2>&1 || true; fi
systemctl disable --now "grigo-check@$new" >/dev/null 2>&1 || true
systemctl stop "grigo-web@$new" 2>/dev/null || true  # No unit yet on the first run.
if systemctl is-active -q "grigo-check@$new"; then echo "The page checker on port $new did not stop"; exit 1; fi
if ss -Hltn "sport = :$new" | grep -q .; then echo "Port $new is used by another program"; exit 1; fi

rm -rf "$dir"
install -d -o ssm-user "$dir"
# Login shell: npm and python3.12 may come from the ssm-user profile.
runuser -l ssm-user -s /bin/bash -c "
  set -euo pipefail
  cd $dir
  curl --proto '=https' --proto-redir '=https' -fsSL https://github.com/Team-GRiGO/GRiGO/archive/$rev.tar.gz | tar xz --strip-components=1
  python3.12 -m venv .venv
  .venv/bin/python -m pip install -q uv==0.14.0
  .venv/bin/uv sync -q --frozen --no-dev
  .venv/bin/python scripts/components.py --s3 >components.log 2>&1 || { echo 'Components failed, see $dir/components.log on the server'; exit 1; }
  GRIGO_ENABLE_NAVER=$naver GRIGO_CONTROL_ORIGIN=$origin nice -n 19 bash infra/ec2/build.sh >build.log 2>&1 || { echo 'Build failed, see $dir/build.log on the server'; exit 1; }
"
# Pages opened before the switch still request the old hashed files.
# Some older files are readable by root only, so copy as root and then give them to the service user.
for app in studio runtime-web; do
  static=apps/$app/out/_next/static
  if [ -d "$old_dir/$static" ]; then
    cp -R "$old_dir/$static/." "$dir/$static/"
    chown -Rh ssm-user "$dir/$static"
  fi
done

# Verify the final export, including retained chunks, before touching the live unit.
runuser -u ssm-user -- /bin/bash -c 'umask 077; cd "$1" && exec .venv/bin/python -I scripts/components.py --check-export >export-check.log 2>&1' _ "$dir" || {
  echo "Component export failed. See $dir/export-check.log on the server."
  exit 1
}

# A SQLite-only build must never start on a host that has switched to RDS.
if [[ "$check_storage" = rds ]]; then check_saved_pages; fi

# The port tells a second deploy of the same commit from the first.
echo "$rev $new" > "$dir/apps/studio/out/release.txt"
chmod 644 "$dir/apps/studio/out/release.txt"

rm -f "$unit_file.prev"
if [ -f "$unit_file" ]; then cp -p "$unit_file" "$unit_file.prev"; fi
trap rollback ERR
install -m 644 "$dir/infra/ec2/grigo-web@.service" "$unit_file"
if [ "$old_unit" = grigo-web-alpha ]; then
  # Its default stop limit (90 s) is shorter than an AI job.
  install -d /etc/systemd/system/grigo-web-alpha.service.d
  printf '[Service]\nTimeoutStopSec=1200\n' > /etc/systemd/system/grigo-web-alpha.service.d/stop.conf
fi
systemctl daemon-reload
systemctl enable --now "grigo-web@$new"
check="X-GRIGO-Internal: 1"  # keeps these checks out of the traffic counts
for path in / "/?site=founder-b" /admin; do
  curl -fsS -H "$check" --max-time 10 --retry 15 --retry-delay 2 --retry-connrefused -o /dev/null "http://127.0.0.1:$new$path"
done
# Login must return to this site. This also proves that the OAuth secret and the database work.
login_paths=(/v1/auth/google /v1/auth/kakao /auth/google /auth/kakao)
if [[ $naver == 1 ]]; then login_paths+=(/v1/auth/naver /auth/naver); fi
for path in "${login_paths[@]}"; do
  callback=$(sed 's|:|%3A|g; s|/|%2F|g' <<<"$origin$path/callback")
  first=$(curl -sS -H "$check" --max-time 10 -o /dev/null -w '%{http_code} %{redirect_url}' "http://127.0.0.1:$new$path/start")
  [[ $first == "307 $origin$path/start?_root=1" ]]
  reply=$(curl -sS -H "$check" --max-time 10 -o /dev/null -w '%{http_code} %{redirect_url}' "http://127.0.0.1:$new$path/start?_root=1")
  [[ $reply == "307 https://"*"redirect_uri=$callback"* ]]
done
# Keep the existing release live if Cognito settings, policy or IAM access are missing.
callback=$(sed 's|:|%3A|g; s|/|%2F|g' <<<"$origin/v1/admin/cognito/callback")
if ! reply=$(curl -s -H "$check" --max-time 75 -o /dev/null -w '%{http_code} %{redirect_url}' "http://127.0.0.1:$new/v1/admin/cognito/start") ||
   [[ $reply != "307 https://"*.auth.*.amazoncognito.com/oauth2/authorize\?*"&redirect_uri=$callback&"* ]]; then
  echo "Operator Cognito preflight failed. Check alpha.env, the Cognito pool and the EC2 role."
  false  # The ERR trap preserves the old release.
fi

# Only a server with the reviewed document locations installed opts in.
# Stage both files away from the active symlink and the recycled app ports.
offline_root=/var/www/grigo-offline
offline_slot=
if nginx -T 2>/dev/null | grep -Fx '# configuration file /etc/nginx/grigo/offline-pages.inc:' >/dev/null; then
  case $(readlink "$offline_root/current") in
    blue) offline_slot=green ;;
    green) offline_slot=blue ;;
    *) echo "Check the offline page installation"; false ;;
  esac
  [[ ! -L "$offline_root/$offline_slot" ]]
  install -d -m 755 "$offline_root/$offline_slot"
  for app in studio runtime-web; do
    page="$dir/apps/$app/offline/unavailable.html"
    [[ -f "$page" && -s "$page" && $(realpath "$page") == "$page" ]]
    install -m 644 "$page" "$offline_root/$offline_slot/$app.html"
  done
fi
point_nginx "$old" "$new"
# Stop the old release only after the public address serves this release.
live=
for _ in {1..10}; do
  live=$(curl -fsS --max-time 10 "$origin/release.txt" || true)
  if [ "$live" = "$rev $new" ]; then
    # Catch changes made by the previous release during the switch.
    check_saved_pages
    break
  fi
  sleep 2
done
[ "$live" = "$rev $new" ]
if [[ -n "$offline_slot" ]]; then
  ln -sfnT "$offline_slot" "$offline_root/next"
  mv -Tf "$offline_root/next" "$offline_root/current"
fi
trap - ERR

# The release is live now. The checker must not fail it, or wait for the old release to stop.
move_checker "$old" "$new" >/dev/null 2>&1 || echo "Page checker is not running. On the server: journalctl -u grigo-check@$new"

# Let old nginx workers pass on their last requests. The stop then waits for running AI jobs.
sleep 5
systemctl disable --now "$old_unit"
echo "DEPLOYED $rev on $new"
