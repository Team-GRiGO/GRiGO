import json
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from botocore.exceptions import ReadTimeoutError
from fastapi.testclient import TestClient
from main import app
from test_admin import ACCOUNTS, enter

from packages import aws_costs, local

URL = "/v1/admin/aws-costs"
AT = datetime(2027, 1, 2, tzinfo=UTC)  # 09:00 in Korea
TICK = timedelta(microseconds=1)
SECRET = "arn:aws:iam::000000000000:role/other"


def day(date, *groups, estimated=True):
    return {
        "TimePeriod": {"Start": date, "End": "unused"}, "Total": {}, "Estimated": estimated,
        "Groups": [{"Keys": [service, "Project$" + project],
                    "Metrics": {"UnblendedCost": {"Amount": amount, "Unit": "USD"}}}
                   for service, project, amount in groups],
    }


def page(*days, token=None):
    return {"ResultsByTime": list(days)} | ({"NextPageToken": token} if token else {})


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        at = AT
    monkeypatch.setattr(aws_costs, "now", lambda: Clock.at)
    return Clock


@pytest.fixture
def aws(monkeypatch, clock):
    """Cost Explorer: answers from replies and keeps the requests."""
    class Client:
        replies, requests = [], []

        def get_cost_and_usage(self, **request):
            self.requests.append(request)
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply() if callable(reply) else reply

    def client(service, *, region_name, config):
        assert (service, region_name) == ("ce", "us-east-1")
        return Client()

    Client.replies, Client.requests = [], []
    monkeypatch.setenv("GRIGO_AWS_COSTS", "1")
    monkeypatch.setattr(boto3, "client", client)
    return Client


@pytest.fixture
def api(monkeypatch, clock):
    monkeypatch.delenv("GRIGO_ADMIN_AUTH_MODE", raising=False)
    monkeypatch.setenv("GRIGO_ADMIN_ACCOUNTS", ", ".join(ACCOUNTS))
    browser = TestClient(app)  # without the lifespan, so that only the test collects
    assert enter(browser, "eyes").status_code == 200
    return browser


def read(api, start="2027-01-01", end="2027-01-02"):
    response = api.get(URL, params={"period": "custom", "start": start, "end": end})
    assert response.status_code == 200
    return response.json()


def stored():
    with local.db() as conn:
        return conn.execute("SELECT kind, id, data FROM records WHERE kind LIKE 'aws%' ORDER BY id").fetchall()


def test_attribution(api, aws):
    aws.replies = [page(
        day("2026-12-31", ("EC2", "GRiGO", "0.1"), estimated=False),
        day("2027-01-01", ("EC2", "GRiGO", "0.2"), ("S3", "GRiGO", "9.7"), ("EC2", "Shared", "6"),
            ("Tax", "", "1.25"), ("SecretService", "Rival", "100"), ("EC2", "grigo", "50")),
    )]
    aws_costs.collect()
    [request] = aws.requests
    assert request["TimePeriod"] == {"Start": "2026-12-01", "End": "2027-01-02"}
    assert request["GroupBy"] == [{"Type": "DIMENSION", "Key": "SERVICE"}, {"Type": "TAG", "Key": "Project"}]
    assert request["Granularity"] == "DAILY" and request["Metrics"] == ["UnblendedCost"]
    found = read(api, "2026-12-31", "2027-01-03")
    assert found["totals"] == {
        "direct": 10, "services": [{"service": "S3", "usd": 9.7}, {"service": "EC2", "usd": 0.3}],
        "shared": 6, "untagged": 1.25, "estimated": True,
    }
    assert found["covered"] == {"first": "2026-12-31", "last": "2027-01-01", "days": 2}
    assert (found["pendingDays"], found["uncollectedDays"]) == (1, 0)
    assert (found["enabled"], found["failed"]) == (True, False)
    assert datetime.fromisoformat(found["lastSuccess"]) == AT
    assert found["queried"] == {"start": "2026-12-01", "end": "2027-01-02"}
    assert read(api, "2026-12-31", "2027-01-01")["totals"]["estimated"] is False
    for text in ("Rival", "SecretService", "100", "50"):
        assert text not in str(stored()) and text not in json.dumps(found)


def test_zero_pending_and_uncollected_days(api, aws):
    aws.replies = [page(
        day("2026-12-29", estimated=False), day("2026-12-30", ("EC2", "Rival", "3")), day("2026-12-31"),
    )]
    aws_costs.collect()
    zero = {"direct": 0, "services": [], "shared": 0, "untagged": 0}
    assert read(api, "2026-12-29", "2026-12-30")["totals"] == zero | {"estimated": False}
    assert read(api, "2026-12-30", "2026-12-31")["totals"] == zero | {"estimated": True}
    for start, end in (("2026-12-31", "2027-01-01"), ("2027-01-01", "2027-01-02"), ("2027-01-02", "2027-01-03")):
        found = read(api, start, end)
        assert (found["totals"], found["covered"], found["pendingDays"], found["uncollectedDays"]) == (None, None, 1, 0)
    before = read(api, "2026-11-30", "2026-12-01")
    assert (before["totals"], before["pendingDays"], before["uncollectedDays"]) == (None, 0, 1)
    month = api.get(URL, params={"period": "month"}).json()
    assert (month["end"], month["pendingDays"]) == ("2027-02-01", 2)  # days still to come are not missing


def test_reply_without_a_known_day_keeps_its_cost(api, aws, clock):
    aws.replies = [page(day("2027-01-01", ("EC2", "GRiGO", "1"))), page()]
    aws_costs.collect()
    clock.at += timedelta(days=1)
    aws_costs.collect()
    found = read(api, "2027-01-01", "2027-01-03")
    assert (found["totals"]["direct"], found["pendingDays"], found["failed"]) == (1, 1, False)


def test_pages_and_corrections(api, aws, clock):
    aws.replies = [
        page(day("2027-01-01", ("EC2", "GRiGO", "1")), token="next"),
        page(day("2027-01-01", ("S3", "GRiGO", "2"))),
        page(day("2027-01-01", ("EC2", "GRiGO", "1.5"), estimated=False)),
    ]
    aws_costs.collect()
    assert [request.get("NextPageToken") for request in aws.requests] == [None, "next"]
    assert read(api)["totals"]["direct"] == 3
    clock.at += timedelta(days=1)
    aws_costs.collect()
    assert read(api)["totals"] == {
        "direct": 1.5, "services": [{"service": "EC2", "usd": 1.5}], "shared": 0, "untagged": 0, "estimated": False,
    }


@pytest.mark.parametrize("second", [
    RuntimeError(SECRET), ReadTimeoutError(endpoint_url=SECRET), page(day("2027-01-01", ("EC2", "GRiGO", "NaN"))), page(day("2020-01-01")), {},
])
def test_a_failed_page_changes_only_the_status(api, aws, clock, caplog, second):
    aws.replies = [page(day("2027-01-01", ("EC2", "GRiGO", "1")))]
    aws_costs.collect()
    before, days = read(api), [row for row in stored() if row[0] == "aws-cost"]
    clock.at += timedelta(days=1)
    aws.replies = [page(day("2027-01-01", ("EC2", "GRiGO", "7")), token="next"), second]
    aws_costs.collect()
    after = read(api)
    assert [row for row in stored() if row[0] == "aws-cost"] == days
    assert after["failed"] and after["lastSuccess"] == before["lastSuccess"]
    assert after["totals"] == before["totals"]
    assert "AWS costs not collected" in caplog.text
    assert SECRET not in caplog.text + str(stored()) + json.dumps(after)


def test_endless_pages_stop(aws):
    aws.replies = [page(token="again")] * 100
    aws_costs.collect()
    assert len(aws.requests) == aws_costs.PAGES


def test_once_a_day_at_nine_in_korea(aws, clock):
    aws.replies = [page() for _ in range(3)]
    clock.at = AT - TICK
    aws_costs.collect()
    aws_costs.collect()  # as after a restart
    assert len(aws.requests) == 1
    clock.at = AT
    aws_costs.collect()
    clock.at = AT + timedelta(days=1) - TICK
    aws_costs.collect()
    assert len(aws.requests) == 2
    clock.at = AT + timedelta(days=1)
    aws_costs.collect()
    assert [request["TimePeriod"]["End"] for request in aws.requests] == ["2027-01-01", "2027-01-02", "2027-01-03"]


def test_retry_after_an_hour(api, aws, clock):
    aws.replies = [RuntimeError(), page(day("2027-01-01", ("EC2", "GRiGO", "1")))]
    aws_costs.collect()
    first = read(api)
    assert (first["failed"], first["lastSuccess"], first["totals"]) == (True, None, None)
    clock.at = AT + aws_costs.RETRY - TICK
    aws_costs.collect()
    assert len(aws.requests) == 1
    clock.at = AT + aws_costs.RETRY
    aws_costs.collect()
    found = read(api)
    assert (found["failed"], found["totals"]["direct"]) == (False, 1)


def test_two_servers_do_not_fetch_twice(api, aws, clock):
    def overlap():
        aws_costs.collect()  # the other server, which finds the database unlocked and the slot taken
        return page(day("2027-01-01", ("EC2", "GRiGO", "1")))

    aws.replies = [overlap]
    aws_costs.collect()
    assert len(aws.requests) == 1 and read(api)["totals"]["direct"] == 1


def test_an_abandoned_claim_expires_and_its_late_result_is_dropped(api, aws, clock):
    def slow():
        clock.at += aws_costs.RETRY
        aws_costs.collect()
        assert len(aws.requests) == 2
        return page(day("2027-01-01", ("EC2", "GRiGO", "1")))

    def newer():
        assert read(api)["failed"]  # the first attempt never finished
        return page(day("2027-01-01", ("EC2", "GRiGO", "2")))

    aws.replies = [slow, newer]
    aws_costs.collect()
    found = read(api)
    assert (found["failed"], found["totals"]["direct"]) == (False, 2)


def test_reading_does_not_wait_for_a_writer(api, aws):
    aws.replies = [page(day("2027-01-01", ("EC2", "GRiGO", "1")))]
    aws_costs.collect()
    with local.db():
        assert aws_costs.period(AT.date() - timedelta(days=1), AT.date())[1]


@pytest.mark.parametrize("value, started", [("0", False), ("1", True)])
def test_the_server_collects_only_when_switched_on(api, aws, monkeypatch, value, started):
    monkeypatch.setenv("GRIGO_AWS_COSTS", value)
    aws.replies = [page(day("2027-01-01", ("EC2", "GRiGO", "1")))]
    with TestClient(app):
        pass  # the thread collects before it first looks at the stop signal
    assert len(aws.requests) == started
    found = read(api)
    assert found["enabled"] is started
    assert (found["totals"] is not None) is started
    assert found["failed"] is False and found["uncollectedDays"] == (not started)


def test_access_and_period(monkeypatch, api):
    assert TestClient(app).get(URL).status_code == 401
    assert api.get(URL).json()["start"] == "2027-01-02"
    for query in ("period=custom", "start=2027-01-01", "period=custom&start=2027-01-01&end=2027-02-02"):
        assert api.get(URL + "?" + query).status_code == 422
