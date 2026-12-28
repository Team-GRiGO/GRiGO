#!/usr/bin/env bash
# Blue-green release on the EC2 host, run as root by GitHub Actions through SSM.
# Usage: deploy.sh <commit sha>
set -Eeuo pipefail
rev=$1
[[ $rev =~ ^[0-9a-f]{40}$ ]]
origin=https://api.grigo.site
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

point_nginx() {
  # No match is normal when a rollback starts before the switch.
  { grep -rlE "127\.0\.0\.1:$1\b" /etc/nginx || true; } | xargs -r sed -i -E "s/127\.0\.0\.1:$1\b/127.0.0.1:$2/g"
  nginx -t 2>/dev/null
  nginx -s reload
}
rollback() {
  trap - ERR
  echo "Deploy failed, keeping $old_unit"
  journalctl -u "grigo-web@$new" -n 20 --no-pager -o cat || true
  point_nginx "$new" "$old"
  systemctl disable --now "grigo-web@$new" || true
  exit 1
}

systemctl stop "grigo-web@$new" 2>/dev/null || true  # No unit yet on the first run.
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
  GRIGO_CONTROL_ORIGIN=$origin nice -n 19 bash infra/ec2/build.sh >build.log 2>&1 || { tail -20 build.log; exit 1; }
"
# Pages opened before the switch still request the old hashed files.
for app in studio runtime-web; do
  static=apps/$app/out/_next/static
  if [ -d "$old_dir/$static" ]; then cp -R "$old_dir/$static/." "$dir/$static/"; fi
done

echo "$rev" > "$dir/apps/studio/out/release.txt"
chmod 644 "$dir/apps/studio/out/release.txt"

install -m 644 "$dir/infra/ec2/grigo-web@.service" /etc/systemd/system/
if [ "$old_unit" = grigo-web-alpha ]; then
  # Its default stop limit (90 s) is shorter than an AI job.
  install -d /etc/systemd/system/grigo-web-alpha.service.d
  printf '[Service]\nTimeoutStopSec=180\n' > /etc/systemd/system/grigo-web-alpha.service.d/stop.conf
fi
systemctl daemon-reload
trap rollback ERR
systemctl enable --now "grigo-web@$new"
# The last path also proves that the OAuth secret and the database work.
for path in / "/?site=founder-b" /v1/auth/google/start; do
  curl -fsS --max-time 10 --retry 15 --retry-delay 2 --retry-connrefused -o /dev/null "http://127.0.0.1:$new$path"
done
point_nginx "$old" "$new"
# Stop the old release only after the public address serves this commit.
live=
for _ in {1..10}; do
  live=$(curl -fsS --max-time 10 "$origin/release.txt" || true)
  if [ "$live" = "$rev" ]; then break; fi
  sleep 2
done
[ "$live" = "$rev" ]
trap - ERR

# Let old nginx workers pass on their last requests. The stop then waits for running AI jobs.
sleep 5
systemctl disable --now "$old_unit"
echo "DEPLOYED $rev on $new"
