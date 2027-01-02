"""Operator audit events in CloudWatch Logs, which the server can write but not read or delete."""

import json
from datetime import UTC, datetime
from os import getenv

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


def enabled():
    return bool(getenv("GRIGO_ADMIN_AUDIT_LOG_GROUP"))


def write(event, result, request_id, **fields):
    """Raise unless the event was stored. Pass only internal IDs, the method and counts."""
    now = datetime.now(UTC)
    # A session of its own: boto3's shared one is not safe to create from several threads.
    logs = boto3.Session().client(
        "logs", region_name=getenv("GRIGO_ADMIN_COGNITO_POOL_ID", "").split("_", 1)[0],
        config=Config(connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 2}),
    )
    stream = {
        "logGroupName": getenv("GRIGO_ADMIN_AUDIT_LOG_GROUP"),
        "logStreamName": now.strftime("%Y/%m/%d"),
    }
    events = [{"timestamp": int(now.timestamp() * 1000), "message": json.dumps({
        "time": now.isoformat(), "event": event, "result": result, "requestId": request_id, **fields,
    })}]
    try:
        reply = logs.put_log_events(**stream, logEvents=events)
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        try:
            logs.create_log_stream(**stream)
        except ClientError as made:
            if made.response["Error"]["Code"] != "ResourceAlreadyExistsException":
                raise
        reply = logs.put_log_events(**stream, logEvents=events)
    if reply.get("rejectedLogEventsInfo"):
        raise RuntimeError("Audit event rejected")
