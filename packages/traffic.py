"""Landing views and API requests, counted in the gateway and kept in CloudWatch."""

import asyncio
import json
import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import lru_cache
from hmac import compare_digest
from os import getenv
from threading import Event as Flag
from threading import Lock, Semaphore, Thread

from fastapi import APIRouter, Request

from packages.local import db, get
from packages.usage import INSERT, WAIT, now, stamp

NAMESPACE = "GRiGO/Traffic"  # infra/ec2/aws-traffic.sh allows writing to this name only
SERVICES = ("control", "public", "login", "admin")
METRICS = {
    "heartbeat": {"MetricName": "Heartbeat"},
    "landing": {"MetricName": "LandingViews"},
    **{name: {"MetricName": "Requests", "Dimensions": [{"Name": "Service", "Value": name}]} for name in SERVICES},
}
INTERNAL = "x-grigo-internal"  # deploy checks, the page checker and E2E send it
MINUTE = 60
KEEP = 24 * 60  # minutes waiting to be sent. CloudWatch is slow to show anything older than a day.
BATCH = 60  # minutes in one call
LOOKUPS = 20  # sessions waiting to be checked


def enabled():
    return getenv("GRIGO_TRAFFIC_METRICS") == "1"


@lru_cache
def client():
    import boto3
    from botocore.config import Config

    # No automatic retry: resending a call that timed out could count it twice.
    config = Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1})
    return boto3.client("cloudwatch", region_name="ap-northeast-2", config=config)


def maybe_stored(error):
    """Whether CloudWatch may have kept the data although the call failed."""
    from botocore.exceptions import ClientError, HTTPClientError
    from botocore.parsers import ResponseParserError

    if isinstance(error, ClientError):
        return error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 500) >= 500
    return isinstance(error, (HTTPClientError, ResponseParserError))


def warn(what, error):
    logging.getLogger(__name__).warning("%s: %s", what, type(error).__name__)


def service(method, path):
    if method in ("OPTIONS", "HEAD"):
        return None
    parts = path.strip("/").split("/")
    if parts[0] == "v1" and len(parts) > 1:
        return {"admin": "admin", "auth": "login"}.get(parts[1], "control")
    if parts[0] == "sites" and parts[2:3] == ["images"]:  # published files, not API calls
        return None
    return {"auth": "login", "sites": "public", "hosts": "public"}.get(parts[0]) if len(parts) > 1 else None


def internal(headers):
    """Our own checks. A visitor must not be able to leave the counts by sending the header."""
    mark, token = headers.get(INTERNAL), getenv("GRIGO_INTERNAL_TOKEN", "")
    if mark is None:
        return False
    # deploy.sh asks the port directly. Everything from outside passes CloudFront, which adds this header.
    return "x-forwarded-for" not in headers or bool(token) and compare_digest(mark.encode(), token.encode())


def since(conn):
    first = get(conn, "*", "traffic-since", "current")
    return datetime.fromisoformat(first) if first else None


class Collector:
    def __init__(self):
        self.started = now()
        self.recorded = False  # whether the start of counting is in the database
        self.minutes = {}  # unsent counts by minute: lost if the server is killed
        self.lock = Lock()
        self.slots = Semaphore(LOOKUPS)
        self.lookups = ThreadPoolExecutor(1, "traffic-session")
        self.stopped = Flag()
        self.worker = Thread(target=self.run, name="traffic", daemon=True)

    def add(self, *names, at=None):
        """Marks the minute as running, unless the view was opened in an earlier one (at)."""
        minute = int((at or now()).timestamp()) // MINUTE * MINUTE
        with self.lock:
            counts = self.minutes.setdefault(minute, Counter())
            counts.update(names)
            if at is None:
                counts["heartbeat"] = 1
            while len(self.minutes) > KEEP:
                del self.minutes[min(self.minutes)]

    def landed(self, request):
        if "grigo_founder" not in request.cookies:
            self.add("landing")
        elif self.slots.acquire(blocking=False):  # the page is already sent and never waits for this
            self.lookups.submit(self.landed_with_cookie, request, now())

    def landed_with_cookie(self, request, at):
        from packages.login import founder_session

        # Not counted when the lookup fails: the cookie lasts as long as the session, so it is most likely a founder.
        try:
            if not founder_session(request):
                self.add("landing", at=at)
        except Exception as error:  # noqa: BLE001
            warn("landing view not counted", error)
        finally:
            self.slots.release()

    def send(self, everything=False):
        current = int(now().timestamp()) // MINUTE * MINUTE
        with self.lock:
            waiting = {at: self.minutes.pop(at) for at in sorted(self.minutes) if everything or at < current}
        while waiting:
            batch = list(waiting)[:BATCH]
            # Counts and heartbeat travel together, so a minute with a heartbeat has its counts.
            data = [
                {**METRICS[name], "Timestamp": datetime.fromtimestamp(at, UTC), "Value": value, "Unit": "Count"}
                for at in batch for name, value in waiting[at].items()
            ]
            try:
                client().put_metric_data(Namespace=NAMESPACE, MetricData=data)
            except Exception as error:  # noqa: BLE001
                lost = maybe_stored(error)
                warn(f"traffic {'may be lost' if lost else 'waits'}, {len(batch)} min", error)
                if lost and everything:  # stopping: this is the only chance to send the rest
                    for at in batch:
                        del waiting[at]
                    continue
                with self.lock:
                    for at in list(waiting)[len(batch) if lost else 0:]:
                        self.minutes.setdefault(at, Counter()).update(waiting[at])
                return
            for at in batch:
                del waiting[at]

    def record_start(self):
        if not self.recorded:
            with db(wait=WAIT) as conn:
                conn.execute(INSERT, ("*", "traffic-since", "current", json.dumps(stamp(self.started))))
            self.recorded = True

    def run(self):
        while True:
            self.add()
            for step in (self.record_start, self.send):
                try:
                    step()
                except Exception as error:  # noqa: BLE001
                    warn("traffic not saved", error)
            if self.stopped.wait(MINUTE - now().timestamp() % MINUTE):
                return

    def stop(self):
        self.stopped.set()
        self.worker.join()
        self.lookups.shutdown()
        self.send(everything=True)

    @asynccontextmanager
    async def lifespan(self, _):
        self.worker.start()
        try:
            yield
        finally:
            await asyncio.to_thread(self.stop)


class Middleware:
    def __init__(self, app, collector):
        self.app = app
        self.collector = collector

    async def __call__(self, scope, receive, send):
        request = Request(scope) if scope["type"] == "http" else None
        if request is None or internal(request.headers):
            return await self.app(scope, receive, send)
        name = service(scope["method"], scope["path"])
        if name:
            self.collector.add(name)
        # ?site= opens a founder's page at the same address.
        if scope["method"] != "GET" or scope["path"] != "/" or "site" in request.query_params:
            return await self.app(scope, receive, send)
        status = None

        async def watch(message):
            nonlocal status
            status = message.get("status", status)
            await send(message)

        await self.app(scope, receive, watch)
        if status == 200:
            self.collector.landed(request)


def install(app):
    if enabled():
        collector = Collector()
        app.add_middleware(Middleware, collector=collector)
        app.include_router(APIRouter(lifespan=collector.lifespan))


def read(start, end, period):
    """The sums of each metric by the epoch second its interval starts at."""
    found, states, more = {name: {} for name in METRICS}, {}, {}
    while True:
        page = client().get_metric_data(
            MetricDataQueries=[
                {"Id": name, "MetricStat": {
                    "Metric": {"Namespace": NAMESPACE, **metric}, "Period": period, "Stat": "Sum",
                }} for name, metric in METRICS.items()
            ],
            StartTime=datetime.fromtimestamp(start, UTC), EndTime=datetime.fromtimestamp(end, UTC), **more,
        )
        for row in page["MetricDataResults"]:
            states[row["Id"]] = row["StatusCode"]  # PartialData until the last page
            for at, value in zip(row["Timestamps"], row["Values"], strict=True):
                found[row["Id"]][int(at.timestamp())] = int(value)
        if not page.get("NextToken"):
            break
        more = {"NextToken": page["NextToken"]}
    if states != dict.fromkeys(METRICS, "Complete"):
        raise RuntimeError("incomplete metric data")
    return found
