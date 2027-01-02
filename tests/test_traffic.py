from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import traffic as api
from botocore.exceptions import ClientError, EndpointConnectionError, ReadTimeoutError
from fastapi.testclient import TestClient
from main import app
from test_admin import ACCOUNTS, enter
from test_https_gateway import fake_origin  # noqa: F401

from packages import login, traffic

URL = "/v1/admin/traffic"
MIDNIGHT = datetime(2026, 12, 31, 15, tzinfo=UTC)  # 2027-01-01 00:00 KST
MINUTE = timedelta(minutes=1)
TODAY = {"period": "custom", "start": "2027-01-01", "end": "2027-01-02"}


class CloudWatch:
    """Adds up what is stored the way CloudWatch does and serves it in small pages."""

    def __init__(self):
        self.stored = Counter()
        self.put_error = self.get_error = None
        self.keeps = False  # whether a failing put is stored all the same
        self.queries = []
        self.page = 500

    @staticmethod
    def key(metric):
        return metric["MetricName"], *(d["Value"] for d in metric.get("Dimensions", []))

    def put_metric_data(self, Namespace, MetricData):
        assert Namespace == traffic.NAMESPACE and len(MetricData) <= 1000
        if not self.put_error or self.keeps:
            for row in MetricData:
                self.stored[self.key(row), row["Timestamp"]] += row["Value"]
        if self.put_error:
            raise self.put_error

    def get_metric_data(self, MetricDataQueries, StartTime, EndTime, NextToken="0"):
        if self.get_error:
            raise self.get_error
        if NextToken == "0":
            self.queries.append((StartTime, EndTime, MetricDataQueries[0]["MetricStat"]["Period"]))
        skip, more, results = int(NextToken), False, []
        for query in MetricDataQueries:
            stat = query["MetricStat"]
            sums = Counter()
            for (key, at), value in self.stored.items():
                if key == self.key(stat["Metric"]) and StartTime <= at < EndTime:
                    sums[int(at.timestamp()) // stat["Period"] * stat["Period"]] += value
            times = sorted(sums)[skip:skip + self.page]
            left = len(sums) > skip + self.page
            more = more or left
            results.append({
                "Id": query["Id"], "StatusCode": "PartialData" if left else "Complete",
                "Timestamps": [datetime.fromtimestamp(t, UTC) for t in times], "Values": [float(sums[t]) for t in times],
            })
        return {"MetricDataResults": results} | ({"NextToken": str(skip + self.page)} if more else {})

    def total(self, *key):
        return sum(value for (name, _), value in self.stored.items() if name == key)


@pytest.fixture(autouse=True)
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_ADMIN_ACCOUNTS", ", ".join(ACCOUNTS))
    for name in ("GRIGO_STORAGE", "GRIGO_SPLIT_DB_TEST", "GRIGO_ADMIN_AUTH_MODE", "GRIGO_FOUNDER_AUTH_MODE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GRIGO_TRAFFIC_METRICS", "1")
    cloud = CloudWatch()
    clock = SimpleNamespace(at=MIDNIGHT, cloud=cloud)
    monkeypatch.setattr(traffic, "now", lambda: clock.at)
    monkeypatch.setattr(traffic, "client", lambda: cloud)
    api.CACHE.clear()
    return clock


def process(world, start, end, landing=0, **requests):
    """One server that ran from start to end, with these counts in its first minute."""
    world.at = start
    server = traffic.Collector()
    server.record_start()
    server.add(*["landing"] * landing, *(name for name, n in requests.items() for _ in range(n)))
    while world.at < end:
        server.add()
        world.at += MINUTE
    server.send()
    return server


def report(user="eyes", status=200, **params):
    with pytest.MonkeyPatch.context() as patch, TestClient(app) as browser:
        patch.setenv("GRIGO_FOUNDER_AUTH_MODE", "mock")  # the operators' local login needs it
        if user:
            assert enter(browser, user).status_code == 200
        found = browser.get(URL, params=params or TODAY)
        assert found.status_code == status
        return found.json()


def refused(code="AccessDenied", status=403):
    return ClientError({"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "PutMetricData")


@pytest.fixture
def gateway(fake_origin, world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GRIGO_TRAFFIC_METRICS", "1")
    return fake_origin[0]


def visit(gateway):
    return TestClient(gateway.create_app(), base_url=gateway.ORIGIN, follow_redirects=False, raise_server_exceptions=False)


@pytest.mark.parametrize("token", ["", "token"])
def test_a_visitor_cannot_leave_the_counts(gateway, world, monkeypatch, token):
    monkeypatch.setenv("GRIGO_INTERNAL_TOKEN", token)
    with visit(gateway) as c:
        for mark in ("1", "", "tokem"):
            c.get("/", headers={"X-Forwarded-For": "203.0.113.1", "X-GRIGO-Internal": mark})
    assert world.cloud.total("LandingViews") == 3


def test_landing_views_and_requests_reach_the_operator(gateway, world, monkeypatch):
    monkeypatch.setenv("GRIGO_INTERNAL_TOKEN", "token")
    with visit(gateway) as c:
        assert [c.get("/").text, c.get("/?denied=1").text] == ["studio", "studio"]
        # Excluded from both.
        c.get("/", headers={"X-GRIGO-Internal": "1"})
        c.get("/v1/auth/me", headers={"X-GRIGO-Internal": "1"})
        outside = {"X-Forwarded-For": "203.0.113.1"}
        c.get("/", headers=outside | {"X-GRIGO-Internal": "token"})
        c.get("/v1/auth/me", headers=outside | {"X-GRIGO-Internal": "token"})
        c.head("/")
        c.head("/v1/auth/me")
        c.options("/")
        c.options("/sites/founder-b/events", headers={"Origin": gateway.ORIGIN})
        for path in ("/?site=founder-b", "/?site=", "/class/", "/admin", "/privacy", "/release.txt", "/health", "/index.html",
                     "/v1", "/auth", "https://api.grigo.site/", "/sites/founder-b/images/asset_upload_" + "0" * 32):
            c.get(path)
        # Four requests, whatever their outcome.
        statuses = [
            c.get("/v1/sites/founder-a/draft").status_code, c.get("/sites/founder-b").status_code,
            c.post("/v1/sites/founder-a/generations", headers={"Origin": "https://bad.example"}).status_code,
            c.get("/v1/auth/me").status_code, c.get("/v1/admin/me").status_code,
        ]
        assert statuses == [401, 200, 403, 200, 401]
    cloud = world.cloud
    assert cloud.total("LandingViews") == 2
    assert {name: cloud.total("Requests", name) for name in traffic.SERVICES} == {
        "control": 2, "public": 1, "login": 1, "admin": 1,
    }
    assert {key for key, _ in cloud.stored} <= {
        ("Heartbeat",), ("LandingViews",), *(("Requests", name) for name in traffic.SERVICES)
    }
    world.at += 8 * MINUTE
    found = report()
    assert (found["status"], found["landing"]) == ("ok", 2)
    assert {row["service"]: row["requests"] for row in found["services"]} == {
        "control": 2, "public": 1, "login": 1, "admin": 1,
    }


def test_a_server_error_is_a_request_but_not_a_view(gateway, world, monkeypatch):
    (gateway.ROOT / "apps/studio/out/index.html").unlink()
    with visit(gateway) as c:
        assert c.get("/").status_code == 500
        monkeypatch.setattr(login, "founder_session", lambda _: 1 / 0)
        assert c.get("/v1/auth/me").status_code == 500
    assert world.cloud.total("LandingViews") == 0
    assert world.cloud.total("Requests", "login") == 1


@pytest.mark.parametrize("session,views", [
    (lambda _: object(), 0), (lambda _: None, 1), (lambda _: 1 / 0, 0),
])
def test_signed_in_founders_are_not_views_and_a_failed_lookup_is_harmless(gateway, world, monkeypatch, session, views):
    monkeypatch.setattr(login, "founder_session", session)
    with visit(gateway) as c:
        c.cookies.set("grigo_founder", "sid", domain="grigo.site")
        assert c.get("/").text == "studio"
    assert world.cloud.total("LandingViews") == views


def test_off_and_staging_never_count(gateway, world, monkeypatch):
    def no_client():
        raise AssertionError("no CloudWatch client")

    monkeypatch.setattr(traffic, "client", no_client)
    monkeypatch.setattr(traffic, "Collector", no_client)
    monkeypatch.setattr(gateway.staging, "revision", lambda *_: "b" * 40)
    gateway.create_app()
    assert gateway.os.environ["GRIGO_TRAFFIC_METRICS"] == "0"
    monkeypatch.setattr(gateway.staging, "revision", lambda *_: None)
    gateway.create_app()
    found = report()
    assert (found["status"], found["landing"], found["days"]) == ("off", None, [])


def test_permissions():
    report(user=None, status=401)
    assert report(user="eyes")["status"] == "waiting"  # on, but nothing was ever counted
    report(period="custom", start="2027-01-01", end="2027-02-02", status=422)


def test_status_follows_the_missed_intervals(world):
    process(world, MIDNIGHT, MIDNIGHT + 10 * MINUTE, landing=3)
    states = []
    for minutes in (12, 13, 17, 18, 22, 23):
        world.at = MIDNIGHT + minutes * MINUTE
        api.CACHE.clear()
        found = report()
        states.append((found["status"], found["landing"], found["missingMinutes"]))
    assert states == [("ok", 3, 0)] * 3 + [("delayed", 3, 0)] * 2 + [("failed", 3, 0)]
    assert found["collectedAt"] == "2027-01-01T00:10:00+09:00"


def test_first_interval_and_an_outage_across_midnight(world):
    process(world, MIDNIGHT, MIDNIGHT + 2 * MINUTE)
    world.at = MIDNIGHT + 7 * MINUTE
    assert report()["status"] == "waiting" and world.cloud.queries == []
    world.at = MIDNIGHT + 8 * MINUTE
    assert report()["status"] == "ok"
    api.CACHE.clear()
    world.at = MIDNIGHT + timedelta(days=1, minutes=8)
    found = report(period="today")
    assert (found["status"], found["landing"], found["covered"]) == ("failed", None, None)


def test_a_lost_minute_shows_although_the_rest_of_its_interval_arrived(world):
    server = process(world, MIDNIGHT, MIDNIGHT + 2 * MINUTE)
    world.cloud.put_error = ReadTimeoutError(endpoint_url="https://x")
    server.add("landing")
    world.at += MINUTE
    server.send()
    world.cloud.put_error = None
    for _ in range(2):
        server.add()
        world.at += MINUTE
    server.send()
    world.at = MIDNIGHT + 8 * MINUTE
    found = report()
    assert (found["status"], found["landing"], found["missingMinutes"]) == ("ok", 0, 1)


def test_stopping_sends_what_a_timeout_left(world):
    world.cloud.put_error = refused()
    server = process(world, MIDNIGHT, MIDNIGHT + 70 * MINUTE)
    world.cloud.put_error = ReadTimeoutError(endpoint_url="https://x")
    send, calls = world.cloud.put_metric_data, []

    def once(**request):
        calls.append(request)
        try:
            send(**request)
        finally:
            world.cloud.put_error = None

    world.cloud.put_metric_data = once
    server.send(everything=True)
    assert len(calls) == 2 and world.cloud.total("Heartbeat") == 10


def test_a_view_belongs_to_the_minute_it_was_opened(world, monkeypatch):
    world.at = MIDNIGHT - timedelta(seconds=1)
    server = traffic.Collector()

    def slow(_):
        world.at = MIDNIGHT + MINUTE

    monkeypatch.setattr(login, "founder_session", slow)
    server.landed(SimpleNamespace(cookies={"grigo_founder": "expired"}))
    server.lookups.shutdown()
    assert server.minutes == {int((MIDNIGHT - MINUTE).timestamp()): {"landing": 1}}


def test_a_remembered_answer_does_not_hide_a_missed_interval(world):
    process(world, MIDNIGHT, MIDNIGHT + 10 * MINUTE)
    world.at = MIDNIGHT + 17.5 * MINUTE
    assert report()["status"] == "ok"
    world.at = MIDNIGHT + 18 * MINUTE
    assert report()["status"] == "delayed"


def test_missing_time_is_not_zero(world):
    process(world, MIDNIGHT, MIDNIGHT + 5 * MINUTE)
    process(world, MIDNIGHT + 20 * MINUTE, MIDNIGHT + 30 * MINUTE)
    world.at = MIDNIGHT + 33 * MINUTE
    found = report()
    assert (found["status"], found["landing"], found["missingMinutes"]) == ("ok", 0, 15)
    assert found["days"] == [{"date": "2027-01-01", "landing": 0, "missingMinutes": 15}]
    # A finished day without any heartbeat is unknown, not zero.
    world.at = MIDNIGHT + timedelta(days=3)
    found = report(period="custom", start="2027-01-02", end="2027-01-03")
    assert (found["landing"], found["missingMinutes"], found["days"][0]["landing"]) == (None, 1440, None)


@pytest.mark.parametrize("error", [refused(), EndpointConnectionError(endpoint_url="https://x")])
def test_refused_counts_wait_and_keep_their_time(world, error):
    world.cloud.put_error = error
    server = process(world, MIDNIGHT, MIDNIGHT + 70 * MINUTE, landing=2, public=1)
    assert not world.cloud.stored
    world.cloud.put_error = None
    server.send()
    server.send()
    assert world.cloud.total("LandingViews") == 2 and world.cloud.total("Heartbeat") == 70
    assert world.cloud.stored[("LandingViews",), MIDNIGHT] == 2
    world.at = MIDNIGHT + 73 * MINUTE
    found = report()
    assert (found["status"], found["landing"], found["missingMinutes"]) == ("ok", 2, 0)


@pytest.mark.parametrize("error", [ReadTimeoutError(endpoint_url="https://x"), refused("InternalFailure", 500)])
@pytest.mark.parametrize("keeps", [True, False])
def test_unknown_outcome_is_never_sent_twice(world, error, keeps):
    world.cloud.put_error, world.cloud.keeps = error, keeps
    server = process(world, MIDNIGHT, MIDNIGHT + 5 * MINUTE, landing=2)
    world.cloud.put_error = None
    server.send()
    assert world.cloud.total("LandingViews") == (2 if keeps else 0)
    world.at = MIDNIGHT + 9 * MINUTE
    assert report()["landing"] == (2 if keeps else None)


def test_unsent_minutes_are_bounded(world):
    world.cloud.put_error = refused()
    server = process(world, MIDNIGHT, MIDNIGHT + timedelta(hours=25))
    assert len(server.minutes) == traffic.KEEP


def test_shutdown_sends_the_current_minute(gateway, world):
    with visit(gateway) as c:
        c.get("/")
        assert world.cloud.total("LandingViews") == 0
    assert world.cloud.total("LandingViews") == 1


def test_two_processes_add_up(world):
    process(world, MIDNIGHT, MIDNIGHT + 10 * MINUTE, landing=2, login=1)
    process(world, MIDNIGHT + 2 * MINUTE, MIDNIGHT + 10 * MINUTE, landing=3, login=1)
    world.at = MIDNIGHT + 13 * MINUTE
    found = report()
    assert (found["status"], found["landing"], found["missingMinutes"]) == ("ok", 5, 0)
    assert found["services"][2] == {"service": "login", "requests": 2}


def test_days_split_at_korean_midnight_across_pages(world):
    world.cloud.page = 100
    process(world, MIDNIGHT - MINUTE, MIDNIGHT, landing=1)
    process(world, MIDNIGHT, MIDNIGHT + timedelta(days=1), landing=2)
    process(world, MIDNIGHT + timedelta(days=1), MIDNIGHT + timedelta(days=1, minutes=5), landing=4)
    world.at += 5 * MINUTE
    assert report()["landing"] == 2
    found = report(period="custom", start="2026-12-31", end="2027-01-03")
    assert [(day["date"], day["landing"]) for day in found["days"]] == [
        ("2026-12-31", 1), ("2027-01-01", 2), ("2027-01-02", 4),
    ]
    assert found["covered"]["start"] == "2026-12-31T23:55:00+09:00"


def test_old_periods_use_hourly_sums(world):
    process(world, MIDNIGHT, MIDNIGHT + 60 * MINUTE, landing=2)
    month = {"period": "custom", "start": "2027-01-01", "end": "2027-02-01"}
    for days, period in ((60, 300), (64, 3600)):
        api.CACHE.clear()
        world.at = MIDNIGHT + timedelta(days=days)
        found = report(**month)
        assert (found["landing"], found["missingMinutes"]) == (2, 31 * 1440 - 60)
        assert world.cloud.queries[-1] == (MIDNIGHT, MIDNIGHT + timedelta(days=31), period)
    world.at = MIDNIGHT + timedelta(days=500)
    asked = len(world.cloud.queries)
    assert report(**month)["covered"] is None and len(world.cloud.queries) == asked


def test_a_query_error_keeps_the_last_value_and_hides_aws_details(world):
    process(world, MIDNIGHT, MIDNIGHT + 10 * MINUTE, landing=2)
    world.at = MIDNIGHT + 13 * MINUTE
    world.cloud.get_error = refused("arn:aws:secret")
    found = report()
    assert (found["status"], found["landing"], found["updatedAt"]) == ("unavailable", None, None)
    world.cloud.get_error = None
    world.at += MINUTE
    good = report()
    report()
    assert good["landing"] == 2 and len(world.cloud.queries) == 1  # the second answer came from memory
    world.cloud.get_error = refused("arn:aws:secret")
    for _ in range(2):
        world.at += 2 * MINUTE
        found = report()
        assert (found["status"], found["landing"], found["updatedAt"]) == ("stale", 2, good["updatedAt"])
        assert "arn" not in str(found)


def test_policy_and_deploy_checks_match_the_code():
    script = Path("infra/ec2/aws-traffic.sh").read_text(encoding="utf8")
    assert f'"cloudwatch:namespace": "{traffic.NAMESPACE}"' in script
    deploy = Path("infra/ec2/deploy.sh").read_text(encoding="utf8")
    checks = [line for line in deploy.splitlines() if "http://127.0.0.1:$new" in line]
    assert len(checks) == 4 and all('-H "$check"' in line for line in checks)
    assert f'check="{traffic.INTERNAL}:' in deploy.lower()
