-- Local disposable databases only. This schema does not grant any access.
CREATE SCHEMA grigo_delivery;
CREATE TABLE grigo_delivery.outbox (
    request_id text PRIMARY KEY,
    payload jsonb NOT NULL,
    digest text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    delivered boolean NOT NULL DEFAULT false,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_error text
);
