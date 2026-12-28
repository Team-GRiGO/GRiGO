-- Prototype: run independently in sandbox and live; choose login membership separately.
REVOKE ALL ON SCHEMA grigo_delivery FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA grigo_delivery FROM PUBLIC;
GRANT USAGE ON SCHEMA grigo_delivery TO grigo_runtime_api, grigo_delivery_worker;
GRANT SELECT ON grigo_delivery.active TO grigo_runtime_api;
GRANT SELECT ON grigo_delivery.environment, grigo_delivery.active, grigo_delivery.receipts
    TO grigo_delivery_worker;
GRANT INSERT ON grigo_delivery.active, grigo_delivery.receipts TO grigo_delivery_worker;
GRANT UPDATE (generation, release_id, spec, digest) ON grigo_delivery.active TO grigo_delivery_worker;
