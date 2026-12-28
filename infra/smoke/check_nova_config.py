"""Check the current process environment without printing credentials or calling AWS."""

import os
import re
import sys


def main() -> int:
    checks = {
        "real mode enabled": os.getenv("GRIGO_AI_MODE") == "real",
        "Seoul region": os.getenv("GRIGO_AI_REGION") == "ap-northeast-2",
        "Nova 2 Lite global profile": os.getenv("GRIGO_AI_MODEL")
        == "global.amazon.nova-2-lite-v1:0",
    }
    auth = os.getenv("GRIGO_AI_AUTH", "bearer")
    token = bool(os.getenv("AWS_BEARER_TOKEN_BEDROCK", "").strip())
    checks["authentication mode and token configuration"] = (
        (auth == "bearer" and token) or (auth == "iam" and not token)
    )
    raw_limit = os.getenv("GRIGO_DAILY_JOB_LIMIT", "")
    checks["local test job limit configured"] = bool(
        re.fullmatch(r"[1-9][0-9]*", raw_limit)
    )
    for name, passed in checks.items():
        print(f"{'OK' if passed else 'MISSING/INVALID'}: {name}")
    print("NOTE: local SQLite limit is not a production or spending cap.")
    print("NOTE: checks do not validate credentials, access, network, or model output.")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
