#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$HOME"
release=$(mktemp -d "$HOME/grigo-launch-XXXXXX")
cd "$release"
rev=3349d62e1dea056033ee02a59681e3166ec2a804
curl --proto '=https' --proto-redir '=https' -fsSL "https://github.com/Team-GRiGO/GRiGO/archive/$rev.tar.gz" -o source.tgz
tar xzf source.tgz --strip-components=1
test -f infra/ec2/gateway.py
if grep -q 'GRIGO_DAILY_JOB_LIMIT' infra/ec2/gateway.py; then exit 1; fi
python3.12 -m venv .venv
.venv/bin/python -m pip install -q uv==0.14.0
.venv/bin/uv sync --frozen --no-dev
.venv/bin/python scripts/components.py --s3 >components.log 2>&1 || { echo "Components failed, see $release/components.log on the server"; exit 1; }
.venv/bin/python -c 'from workers.ai.sections.generate import generate'
export GRIGO_CONTROL_ORIGIN=https://grigo.site
bash infra/ec2/build.sh >build.log 2>&1 || { tail -12 build.log; exit 1; }
test -s apps/studio/out/index.html
test -s apps/runtime-web/out/index.html
test ! -e .env
unit=grigo-web-alpha
if sudo systemctl is-active --quiet "$unit"; then echo "Already active, check existing service"; exit 1; fi
sudo test ! -e "/etc/systemd/system/$unit.service"
sudo install -d -m 700 /etc/grigo
sudo systemctl show grigo-backend-test -p Environment --value | tr ' ' '\n' | grep -E '^GRIGO_(OPENAI_SECRET_ARN|AI_MODEL)=[a-zA-Z0-9:./_-]+$' > launch.env
grep -q '^GRIGO_OPENAI_SECRET_ARN=arn:aws:secretsmanager:ap-northeast-2:' launch.env
grep -q '^GRIGO_AI_MODEL=' launch.env
cat >>launch.env <<EOF
GRIGO_CONTROL_ORIGIN=https://grigo.site
GRIGO_OAUTH_SECRET_ARN=grigo/oauth
GRIGO_DATA=/var/lib/grigo-alpha
PYTHONPATH=$release:$release/apps/control-api:$release/apps/runtime-api
AWS_REGION=ap-northeast-2
EOF
sudo install -m 600 launch.env /etc/grigo/alpha.env
cat >alpha.service <<EOF
[Unit]
Description=GRiGO OAuth alpha
After=network-online.target
Wants=network-online.target
[Service]
User=ssm-user
WorkingDirectory=$release
StateDirectory=grigo-alpha
StateDirectoryMode=0700
UMask=0077
EnvironmentFile=/etc/grigo/alpha.env
ExecStart=$release/.venv/bin/python -m uvicorn infra.ec2.gateway:create_app --factory --host 127.0.0.1 --port 8010 --no-access-log
NoNewPrivileges=true
Restart=on-failure
RestartSec=10
[Install]
WantedBy=multi-user.target
EOF
sudo install -m 644 alpha.service "/etc/systemd/system/$unit.service"
sudo systemctl daemon-reload
sudo systemctl start "$unit"
curl -fsS --retry 8 --retry-delay 2 --retry-connrefused http://127.0.0.1:8010/ -o /dev/null
.venv/bin/python - <<'PY'
import httpx
from urllib.parse import parse_qs,urlsplit
with httpx.Client(base_url="http://127.0.0.1:8010",trust_env=False) as c:
    for path in ("/","/?site=founder-b","/sites/founder-b"):
        assert c.get(path).status_code == 200, path
    for prefix in ("/v1/auth","/auth"):
        for provider in ("google","kakao"):
            path=f"{prefix}/{provider}"
            first=c.get(path+"/start")
            assert first.status_code == 307, first.status_code
            assert first.headers["location"]=="https://grigo.site"+path+"/start?_root=1"
            assert "set-cookie" not in first.headers
            result=c.get(path+"/start?_root=1")
            assert result.status_code in (302,307), result.status_code
            assert parse_qs(urlsplit(result.headers["location"]).query)["redirect_uri"]==["https://grigo.site"+path+"/callback"]
    assert c.get("/v1/sites/founder-a/report",headers={"Authorization":"Bearer dev-a"}).status_code in (401,403)
    print("SCREENS_OK OAUTH_START_OK DEV_TOKEN_BLOCKED")
PY
sudo systemctl enable "$unit"
echo "ALPHA_READY $rev"
