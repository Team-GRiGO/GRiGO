-- Local disposable databases only. This schema does not grant any access.
CREATE SCHEMA grigo_delivery;
CREATE TABLE grigo_delivery.environment (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    target text NOT NULL CHECK (target IN ('sandbox', 'live'))
);
CREATE TABLE grigo_delivery.active (
    site_id text PRIMARY KEY,
    generation integer NOT NULL CHECK (generation >= 0),
    release_id text,
    spec jsonb,
    digest text,
    CHECK ((generation = 0 AND release_id IS NULL AND spec IS NULL AND digest IS NULL)
        OR (generation > 0 AND release_id IS NOT NULL AND spec IS NOT NULL AND digest IS NOT NULL))
);
CREATE TABLE grigo_delivery.receipts (
    request_id text PRIMARY KEY,
    digest text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$')
);
