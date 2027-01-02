import base64
import json
import logging
from urllib.parse import parse_qs, urlsplit

import botocore.session
import httpx
import pytest
from botocore.exceptions import ClientError, ConnectTimeoutError
from botocore.validate import validate_parameters
from fastapi.testclient import TestClient
from main import app
from test_admin import COGNITO_SETTINGS

from packages import (
    admin_cognito,
    admin_login,
    login,
    operator_audit,
    operator_recovery,
)
from packages.local import db, get

ME = "/v1/admin/me"
SUB = COGNITO_SETTINGS["GRIGO_ADMIN_COGNITO_SUB"]
POOL = COGNITO_SETTINGS["GRIGO_ADMIN_COGNITO_POOL_ID"]
GROUP = "/grigo/operator-audit"
MODELS = {name: botocore.session.get_session().get_service_model(name) for name in ("logs", "cognito-idp")}
STEPS = ["admin_get_user", "started", "admin_delete_software_token", "admin_user_global_sign_out", "finished"]


def refused(code, operation="call"):
    return ClientError({"Error": {"Code": code, "Message": "secret upstream detail"}}, operation)


class Aws:
    """Accepts only real operations and parameters, and remembers what was done."""

    def __init__(self):
        self.steps, self.events, self.streams = [], [], set()
        self.fail, self.during = {}, {}
        self.registered = True
        self.user = SUB

    def client(self, service, region_name, config):
        assert region_name == "ap-northeast-2"
        return Client(self, MODELS[service])

    def called(self, step):
        self.steps.append(step)
        if step in self.during:
            self.during.pop(step)()
        if step in self.fail:
            raise self.fail[step]

    def create_log_stream(self, logGroupName, logStreamName):
        self.streams.add(logStreamName)

    def put_log_events(self, logGroupName, logStreamName, logEvents):
        assert logGroupName == GROUP
        if logStreamName not in self.streams:
            raise refused("ResourceNotFoundException")
        event = json.loads(logEvents[0]["message"])
        self.called(event["result"])
        self.events.append(event)
        return {}

    def admin_get_user(self, **user):
        self.called("admin_get_user")
        return {"Username": "name", "UserAttributes": [
            {"Name": "email", "Value": "person@example.com"}, {"Name": "sub", "Value": self.user},
        ]}

    def admin_delete_software_token(self, **user):
        self.called("admin_delete_software_token")
        if not self.registered:
            raise refused("ResourceNotFoundException")
        self.registered = False

    def admin_user_global_sign_out(self, **user):
        self.called("admin_user_global_sign_out")


class Client:
    def __init__(self, aws, model):
        self.aws, self.model = aws, model

    def __getattr__(self, name):
        shape = self.model.operation_model("".join(part.title() for part in name.split("_"))).input_shape

        def call(**params):
            validate_parameters(params, shape)
            if "UserPoolId" in params:
                assert params == {"UserPoolId": POOL, "Username": SUB}
            return getattr(self.aws, name)(**params)

        return call


@pytest.fixture
def aws(monkeypatch):
    fake = Aws()
    monkeypatch.setattr("boto3.Session", lambda: fake)
    return fake


@pytest.fixture
def clock(monkeypatch):
    now = [int(admin_cognito.time())]
    for module in (admin_cognito, login, operator_recovery):
        monkeypatch.setattr(module, "time", lambda: now[0])
    return now


class Operator:
    """The operator's browser against the real login endpoints."""

    def __init__(self, browser):
        self.browser = browser
        self.verified = SUB

    def start(self):
        reply = self.browser.get("/v1/admin/cognito/start")
        return parse_qs(urlsplit(reply.headers["location"]).query)["state"][0]

    def finish(self, state, code="secret-code"):
        reply = self.browser.get("/v1/admin/cognito/callback", params={"state": state, "code": code})
        return reply.headers["location"].partition("studio.example")[2]

    def sign_in(self):
        return self.finish(self.start())

    def status(self):
        return self.browser.get(ME).status_code


@pytest.fixture
def operator(monkeypatch, tmp_path, clock):
    for key, value in {
        **COGNITO_SETTINGS,
        "GRIGO_DATA": str(tmp_path),
        "GRIGO_CONTROL_ORIGIN": "https://control.example",
        "GRIGO_STUDIO_ORIGIN": "https://studio.example",
        "GRIGO_ADMIN_AUDIT_LOG_GROUP": GROUP,
        "GRIGO_ADMIN_MFA_APPROVER": "approver-1",
    }.items():
        monkeypatch.setenv(key, value)
    with login.login_store():  # a server in use already has the login table
        pass
    monkeypatch.setattr(admin_cognito, "checked_domain", lambda *args: "https://pool.example")

    def token(url, *, data, timeout):
        claims = base64.urlsafe_b64encode(json.dumps({
            "iss": f"https://cognito-idp.ap-northeast-2.amazonaws.com/{POOL}", "aud": "operator-client",
            "token_use": "id", "sub": SUB, "auth_time": clock[0], "acr": admin_cognito.TOTP_LEVEL,
            "amr": ["pwd", "otp", "mfa"], "email": "person@example.com",
        }).encode()).decode()
        return httpx.Response(200, json={"access_token": "secret-token", "id_token": f"h.{claims}.s"},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(admin_cognito.httpx, "post", token)
    with TestClient(app, base_url="https://control.example", follow_redirects=False) as browser:
        user = Operator(browser)
        monkeypatch.setattr(admin_cognito.httpx, "get", lambda url, **_: httpx.Response(
            200, json={"sub": user.verified}, request=httpx.Request("GET", url)))
        yield user


@pytest.fixture
def run(monkeypatch, capsys):
    def command(approver="approver-1", method="in-person", answer="RESET"):
        monkeypatch.setattr("sys.argv", ["operator_recovery", "--approver", approver, "--method", method])
        monkeypatch.setattr("builtins.input", lambda _: answer)
        try:
            operator_recovery.main()
        except SystemExit as stop:
            assert stop.code not in (0, None)
            return str(stop.code)
        return capsys.readouterr().out

    return command


def marker_in(conn):
    return get(conn, *admin_cognito.RECOVERY)


def marker():
    with db() as conn:
        return marker_in(conn)


def results(aws):
    return [event["result"] for event in aws.events]


def test_recovery_ends_logins_and_is_audited_until_registration(aws, operator, run, clock):
    assert operator.sign_in() == "/admin"
    assert operator.status() == 200
    session = operator.browser.cookies[admin_login.COOKIE]
    aws.steps.clear()
    aws.events.clear()

    shown = run()
    assert "초기화를 마쳤습니다" in shown and "끝낸 로그인: 1개" in shown
    assert aws.steps == STEPS
    assert operator.status() == 401
    assert admin_cognito.mfa_expiry(session) is None
    request_id = aws.events[0]["requestId"]
    assert request_id in shown

    clock[0] += 5
    assert operator.sign_in() == "/admin"
    assert operator.status() == 200
    assert operator.sign_in() == "/admin"
    assert results(aws) == ["started", "finished", "ok", "re-registered", "ok"]
    who = {"operator": SUB, "approver": "approver-1", "method": "in-person"}
    told = [{k: v for k, v in event.items() if k != "time"} for event in aws.events]
    recovery = {"event": "operator-mfa-recovery", "requestId": request_id}
    assert told[0] == {**recovery, **who, "result": "started", "sessionsEnded": 0, "authenticatorsRemoved": 0}
    assert told[1] == {**recovery, **who, "result": "finished", "sessionsEnded": 1, "authenticatorsRemoved": 1}
    assert told[3] == {**recovery, "result": "re-registered", "operator": SUB}
    assert set(told[2]) == {"event", "result", "requestId", "operator"}
    assert marker()["requestId"] is None


@pytest.mark.parametrize("change", [
    {"GRIGO_ADMIN_AUTH_MODE": ""}, {"GRIGO_ADMIN_COGNITO_SUB": ""}, {"GRIGO_ADMIN_AUDIT_LOG_GROUP": ""},
    {"GRIGO_ADMIN_MFA_APPROVER": ""}, {"GRIGO_ADMIN_MFA_APPROVER": "person@example.com"},
])
def test_incomplete_settings_change_nothing(aws, operator, run, monkeypatch, change):
    assert operator.sign_in() == "/admin"
    aws.steps.clear()
    with monkeypatch.context() as settings:
        for key, value in change.items():
            settings.setenv(key, value)
        # The configured value is given, so only the setting itself can be what stops it.
        assert "바뀐 것은 없습니다" in run(approver=change.get("GRIGO_ADMIN_MFA_APPROVER", "approver-1"))
    assert aws.steps == []
    assert operator.status() == 200


@pytest.mark.parametrize("wrong", [
    {"approver": "someone-else"}, {"approver": ""}, {"method": "phone"}, {"answer": "yes"}, {"answer": ""},
])
def test_wrong_request_changes_nothing(aws, operator, run, wrong):
    assert operator.sign_in() == "/admin"
    aws.steps.clear()
    run(**wrong)
    assert aws.steps == []
    assert operator.status() == 200


@pytest.mark.parametrize("step", STEPS)
def test_each_failure_is_reported_and_a_second_run_completes(aws, operator, run, clock, step):
    assert operator.sign_in() == "/admin"
    aws.events.clear()
    aws.fail[step] = refused("AccessDeniedException")
    shown = run()
    assert "마치지 못했습니다" in shown and "AccessDeniedException" in shown
    assert "secret" not in shown
    untouched = step in STEPS[:2]
    assert ("바뀐 것은 없습니다" in shown) == untouched
    assert operator.status() == (200 if untouched else 401)
    assert ("잃어버린 인증 앱 삭제: 완료" in shown) == (step in STEPS[3:])
    assert "감사 기록: 완료: 완료" not in shown
    assert results(aws) == ([] if untouched else ["started", "failed"])
    if step == "admin_delete_software_token":
        assert aws.events[-1]["authenticatorsRemoved"] is None

    aws.fail.clear()
    aws.events.clear()
    clock[0] += 5
    assert "초기화를 마쳤습니다" in run()
    assert results(aws) == ["started", "finished"]
    assert aws.events[1]["authenticatorsRemoved"] == (0 if step in STEPS[3:] else 1)
    assert operator.status() == 401
    clock[0] += 5
    assert operator.sign_in() == "/admin"
    assert aws.events[-1]["result"] == "re-registered"
    assert aws.events[-1]["requestId"] == aws.events[0]["requestId"]


def test_audit_lost_midway_is_not_reported_as_recorded(aws, operator, run):
    aws.fail = dict.fromkeys(("finished", "failed"), ConnectTimeoutError(endpoint_url="https://logs.example"))
    shown = run()
    assert "감사 기록에 남기지 못했습니다" in shown and "logs.example" not in shown


def test_another_user_in_the_pool_is_refused(aws, operator, run):
    aws.user = "other-user"
    assert "바뀐 것은 없습니다" in run()
    assert aws.steps == ["admin_get_user"]


def test_failed_reset_does_not_wait_for_registration(aws, operator, run, clock):
    aws.fail["admin_delete_software_token"] = refused("InternalErrorException")
    run()
    clock[0] += 5
    assert operator.sign_in() == "/admin?login=failed"  # nobody knows yet whether the lost app is gone
    clock[0] += operator_recovery.HOLD
    # The old authenticator still works, so this login proves nothing.
    assert operator.sign_in() == "/admin"
    assert "re-registered" not in results(aws)


def test_login_during_the_reset_is_refused(aws, operator, run, clock):
    reached = []

    def sign_in():
        clock[0] += 5
        reached.append(operator.sign_in())

    aws.during["admin_delete_software_token"] = sign_in
    assert "초기화를 마쳤습니다" in run()
    assert reached == ["/admin?login=failed"]
    assert operator.status() == 401
    assert "re-registered" not in results(aws)


def test_login_begun_before_the_reset_is_refused(aws, operator, run, clock, monkeypatch):
    state = operator.start()
    exchange = admin_cognito.httpx.post

    # The flow row is already used up when the reset runs, so deleting rows cannot stop it.
    def slow(*args, **kwargs):
        clock[0] += 5
        run()
        return exchange(*args, **kwargs)

    with monkeypatch.context() as waiting:
        waiting.setattr(admin_cognito.httpx, "post", slow)
        assert operator.finish(state) == "/admin?login=failed"
    assert operator.status() == 401
    assert marker()["requestId"]
    unused = operator.start()
    run()
    assert operator.finish(unused) == "/admin?login=failed"
    assert "re-registered" not in results(aws)


def test_registration_is_audited_by_a_later_login_if_the_first_audit_failed(aws, operator, run, clock):
    run()
    clock[0] += 5
    aws.fail["re-registered"] = refused("ThrottlingException")
    assert operator.sign_in() == "/admin"
    assert operator.status() == 200
    assert marker()["requestId"]
    aws.fail.clear()
    assert operator.sign_in() == "/admin"
    assert results(aws).count("re-registered") == 1
    assert marker()["requestId"] is None


def test_two_servers_audit_one_registration(aws, operator, run, clock):
    run()
    clock[0] += 5
    aws.during["re-registered"] = lambda: admin_cognito.audit_registration(SUB, clock[0])
    assert operator.sign_in() == "/admin"
    assert results(aws).count("re-registered") == 1
    assert marker()["requestId"] is None


def test_a_server_killed_while_auditing_leaves_it_to_a_later_login(aws, operator, run, clock):
    run()
    with db() as conn:
        admin_cognito.put(conn, *admin_cognito.RECOVERY, marker_in(conn) | {"claimed": clock[0]})
    clock[0] += 5
    assert operator.sign_in() == "/admin" and "re-registered" not in results(aws)
    clock[0] += admin_cognito.CLAIM_TTL
    assert operator.sign_in() == "/admin" and results(aws).count("re-registered") == 1


def test_login_outcomes_are_audited_without_private_data(aws, operator, caplog):
    for forged in ("", "unknown", "x" * 129):
        operator.start()
        assert operator.finish(forged) == "/admin?login=failed"
    operator.browser.cookies.clear()
    assert operator.finish("unknown") == "/admin?login=failed"
    assert aws.events == [] and caplog.text.count("ADMIN_COGNITO result=failed") == 4
    assert operator.finish(operator.start(), code="") == "/admin?login=failed"
    operator.verified = "other-user"
    assert operator.sign_in() == "/admin?login=denied"
    operator.verified = SUB
    assert operator.sign_in() == "/admin"
    assert results(aws) == ["failed", "denied", "ok"]
    for event, keys in zip(aws.events, ({}, {}, {"operator"}), strict=True):
        assert set(event) == {"time", "event", "result", "requestId", *keys}
        assert event["requestId"] in caplog.text
    sent = json.dumps(aws.events)
    assert all(word not in sent for word in ("secret", "other-user", "example.com", "testclient"))


@pytest.mark.parametrize("error", [refused("AccessDeniedException"), ConnectTimeoutError(endpoint_url="https://logs")])
def test_login_works_when_the_audit_fails(aws, operator, caplog, error):
    aws.fail["ok"] = error
    with caplog.at_level(logging.ERROR):
        assert operator.sign_in() == "/admin"
    assert operator.status() == 200
    assert "ADMIN_AUDIT result=failed" in caplog.text
    assert "secret" not in caplog.text


def test_many_failures_cannot_hold_up_the_server(aws, operator, caplog):
    for _ in range(4):
        assert admin_cognito._failure_audits.acquire(blocking=False)
    try:
        assert operator.finish(operator.start(), code="") == "/admin?login=failed"
        assert results(aws) == [] and "ADMIN_AUDIT result=skipped" in caplog.text
        operator.verified = "other-user"
        assert operator.sign_in() == "/admin?login=denied"
        operator.verified = SUB
        assert operator.sign_in() == "/admin"
        assert results(aws) == ["denied", "ok"]
    finally:
        for _ in range(4):
            admin_cognito._failure_audits.release()


def test_missing_database_changes_nothing(aws, operator, run, monkeypatch, tmp_path):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "misspelled"))
    assert "바뀐 것은 없습니다" in run()
    assert aws.steps == [] and not (tmp_path / "misspelled").exists()
    (tmp_path / "misspelled").mkdir()
    (tmp_path / "misspelled/mock.sqlite").touch()
    assert "바뀐 것은 없습니다" in run() and aws.steps == []


def test_login_sends_nothing_when_the_audit_is_off(aws, operator, monkeypatch):
    monkeypatch.delenv("GRIGO_ADMIN_AUDIT_LOG_GROUP")
    assert operator.sign_in() == "/admin"
    assert aws.steps == []


def test_rejected_audit_event_is_a_failure(aws, operator, monkeypatch):
    monkeypatch.setattr(aws, "put_log_events", lambda **_: {"rejectedLogEventsInfo": {"expiredLogEventEndIndex": 1}})
    with pytest.raises(RuntimeError):
        operator_audit.write("operator-login", "ok", "id")
