-- Prototype: provision these NOLOGIN roles separately; run as schema owner.
-- Login roles inherit only the specific application role they need.
REVOKE ALL ON SCHEMA grigo_delivery FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA grigo_delivery FROM PUBLIC;
GRANT USAGE ON SCHEMA grigo_delivery TO grigo_control_api, grigo_delivery_worker;
GRANT SELECT ON grigo_delivery.outbox TO grigo_control_api;
GRANT INSERT (request_id, payload, digest) ON grigo_delivery.outbox TO grigo_control_api;
GRANT SELECT ON grigo_delivery.outbox TO grigo_delivery_worker;
GRANT UPDATE (delivered, attempts, next_attempt_at, last_error)
    ON grigo_delivery.outbox TO grigo_delivery_worker;
