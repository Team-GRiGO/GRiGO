"""Reset the designated operator's lost authenticator app after an in-person identity check.

Run on the server: python -m packages.operator_recovery --approver <id> --method in-person
"""

import argparse
import re
import sqlite3
from contextlib import closing
from os import getenv
from secrets import token_urlsafe
from time import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi import HTTPException

from packages import admin_cognito, operator_audit
from packages.admin_cognito import RECOVERY, RECOVERY_EVENT, SESSION_KIND
from packages.cutover import maintenance_lock, storage_mode
from packages.local import ROOT, get, put
from packages.login import login_store

# Keeps emails and real names out of the audit.
APPROVER = re.compile(r"[a-z0-9._-]{3,32}")
HOLD = 600  # seconds without logins if the reset stops midway, when the lost app may still work
STEPS = (
    "운영자 계정 확인",
    "감사 기록: 시작",
    "기존 로그인 종료",
    "잃어버린 인증 앱 삭제",
    "재등록 대기 표시와 로그인 재확인",
    "Cognito 로그인 토큰 무효화",
    "감사 기록: 완료",
)


def check_storage():
    # db() would create an empty database at a wrong path, and no login would really end.
    if storage_mode() == "sqlite":
        path = ROOT / getenv("GRIGO_DATA", ".local-data") / "mock.sqlite"
        try:
            with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as conn:
                conn.execute("SELECT 1 FROM logins LIMIT 1")
        except sqlite3.Error:
            raise RuntimeError("No login database") from None


def end_logins(request_id=None, hold=0):
    """Also refuses logins that began before the hold ends. Only a new request_id awaits re-registration."""
    with login_store() as conn:
        ended = conn.execute(
            """DELETE FROM logins WHERE site='admin'
               AND kind IN ('cognito-flow', 'cognito-session', 'cognito-mfa') RETURNING kind"""
        ).fetchall()
        pending = request_id or (get(conn, *RECOVERY) or {}).get("requestId")
        put(conn, *RECOVERY, {"at": int(time()) + hold, "requestId": pending})
    return sum(kind == SESSION_KIND for (kind,) in ended)


def delete_authenticator(cognito, user):
    try:
        cognito.admin_delete_software_token(**user)
    except ClientError as exc:
        # The user was just found, so per the API reference no authenticator is registered.
        if exc.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        return 0
    return 1


def recover(approver, method):
    pool, _, subject = admin_cognito.config()
    user = {"UserPoolId": pool, "Username": subject}
    request_id = token_urlsafe(16)
    counts = {"sessionsEnded": 0, "authenticatorsRemoved": 0}
    done = 0

    def audit(result):
        operator_audit.write(
            RECOVERY_EVENT, result, request_id,
            operator=subject, approver=approver, method=method, **counts,
        )

    try:
        cognito = boto3.Session().client(
            "cognito-idp", region_name=pool.split("_", 1)[0],
            # No automatic retry: after a lost reply it would report the deleted app as already gone.
            config=Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1}),
        )
        found = cognito.admin_get_user(**user)["UserAttributes"]
        if {"Name": "sub", "Value": subject} not in found:
            raise ValueError("Another user")
        done = 1
        audit("started")
        done = 2
        counts["sessionsEnded"] += end_logins(hold=HOLD)
        done = 3
        counts["authenticatorsRemoved"] = None  # unknown if the reply is lost
        counts["authenticatorsRemoved"] = delete_authenticator(cognito, user)
        done = 4
        counts["sessionsEnded"] += end_logins(request_id)
        done = 5
        cognito.admin_user_global_sign_out(**user)
        done = 6
        audit("finished")
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - report every stop, without upstream details
        recorded = False
        if done >= 2:
            try:
                audit("failed")
                recorded = True
            except Exception:  # noqa: BLE001, S110 - reported below
                pass
        raise SystemExit(stopped(done, exc, request_id, recorded)) from None
    return request_id, counts


def stopped(done, exc, request_id, recorded):
    code = exc.response["Error"]["Code"] if isinstance(exc, ClientError) else type(exc).__name__
    states = ["완료" if n < done else "실패 또는 결과 확인 못 함" if n == done else "하지 않음"
              for n in range(len(STEPS))]
    lines = [f"인증 앱 초기화를 마치지 못했습니다. (요청 번호 {request_id}, 오류 {code})",
             *(f"- {step}: {state}" for step, state in zip(STEPS, states, strict=True))]
    if done < 2:
        lines.append("바뀐 것은 없습니다. 원인을 해결한 뒤 다시 실행해 주세요.")
    else:
        lines += [
            "실패를 감사 기록에 남겼습니다." if recorded else "실패를 감사 기록에 남기지 못했습니다. 따로 적어 두고 AWS 관리자에게 알려 주세요.",
            "잃어버린 인증 앱을 쓸 수 없도록 운영자 로그인이 최대 10분 동안 막힐 수 있습니다.",
            "원인을 해결한 뒤 같은 명령을 다시 실행해 주세요. 그사이 새로 등록한 인증 앱이 있으면 함께 지워지므로 다시 등록해야 합니다.",
        ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approver", required=True)
    parser.add_argument("--method", required=True, choices=["in-person"])
    args = parser.parse_args()
    try:
        admin_cognito.config()
    except HTTPException:
        raise SystemExit("운영자 Cognito 로그인 설정(GRIGO_ADMIN_AUTH_MODE, GRIGO_ADMIN_COGNITO_*)을 확인해 주세요. 바뀐 것은 없습니다.") from None
    if not operator_audit.enabled():
        raise SystemExit("GRIGO_ADMIN_AUDIT_LOG_GROUP을 설정해 주세요. 감사 기록 없이는 실행하지 않습니다. 바뀐 것은 없습니다.")
    approver = getenv("GRIGO_ADMIN_MFA_APPROVER", "")
    if not APPROVER.fullmatch(approver):
        raise SystemExit("GRIGO_ADMIN_MFA_APPROVER에 승인자 ID(영문 소문자, 숫자, . _ - 3~32자)를 설정해 주세요. 바뀐 것은 없습니다.")
    if args.approver != approver:
        raise SystemExit("지정된 승인자가 아닙니다. 바뀐 것은 없습니다.")
    print("운영자를 직접 만나 본인인지 확인한 경우에만 계속해 주세요.\n"
          "운영자의 모든 로그인을 끝내고 등록된 인증 앱을 지웁니다.\n"
          "초기화한 뒤에는 비밀번호만으로 새 인증 앱을 등록할 수 있습니다. 비밀번호가 알려졌을 수 있으면 먼저 바꿔 주세요.")
    try:
        answer = input("계속하려면 RESET을 입력해 주세요: ")
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer.strip() != "RESET":
        raise SystemExit("취소했습니다. 바뀐 것은 없습니다.")
    try:
        with maintenance_lock():
            check_storage()
            request_id, counts = recover(approver, args.method)
    except (RuntimeError, OSError) as exc:
        raise SystemExit(f"저장소를 열 수 없어 시작하지 않았습니다. 바뀐 것은 없습니다. (오류 {type(exc).__name__})") from None
    removed = "인증 앱을 지웠습니다." if counts["authenticatorsRemoved"] else "등록된 인증 앱이 이미 없었습니다."
    print(f"초기화를 마쳤습니다. {removed} 끝낸 로그인: {counts['sessionsEnded']}개 (요청 번호 {request_id})\n"
          "지금 바로 운영자가 /admin에 로그인해 새 인증 앱을 등록하도록 해 주세요.")


if __name__ == "__main__":
    main()
