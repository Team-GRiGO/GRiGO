#!/bin/bash
set -eu
: "${GRIGO_CONTROL_ORIGIN:?HTTPS origin required}"
export NEXT_PUBLIC_CONTROL_API="$GRIGO_CONTROL_ORIGIN"
export NEXT_PUBLIC_RUNTIME_API="$GRIGO_CONTROL_ORIGIN"
export NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN="$GRIGO_CONTROL_ORIGIN"
export NEXT_PUBLIC_AUTH_MODE=oauth NEXT_PUBLIC_FOUNDER_AUTH_MODE=oauth
export NEXT_PUBLIC_ENABLE_NAVER=0
if [ "$GRIGO_CONTROL_ORIGIN" = https://grigo.site ] && [ "${GRIGO_ENABLE_NAVER:-0}" = 1 ]; then
  export NEXT_PUBLIC_ENABLE_NAVER=1
fi
export NEXT_PUBLIC_GRIGO_STAGE_SHA=
if [ "$GRIGO_CONTROL_ORIGIN" = https://staging.grigo.site ]; then
  : "${GRIGO_STAGE_SHA:?Approved staging revision required}"
  python3 infra/ec2/staging.py
  export NEXT_PUBLIC_STATIC_PUBLISH=0
  export NEXT_PUBLIC_GRIGO_STAGE_SHA="$GRIGO_STAGE_SHA"
elif [ -n "${GRIGO_STAGE_SHA:-}" ]; then
  echo "A staging revision cannot be used on another origin." >&2
  exit 1
fi
export GRIGO_RUNTIME_ASSET_PREFIX=/class NEXT_PUBLIC_OFFLINE=0
npm ci --no-audit --no-fund
npm run build
# Keep the gateway and both exports in sync even when restarting an old release.
printf '%s\n' "$NEXT_PUBLIC_ENABLE_NAVER" > .naver-enabled
if [ -n "$NEXT_PUBLIC_GRIGO_STAGE_SHA" ]; then
  python3 infra/ec2/staging.py --seal
fi
