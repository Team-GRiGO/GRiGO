-- Prototype: run independently in sandbox and live; choose login membership separately.
REVOKE ALL ON SCHEMA grigo_delivery FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA grigo_delivery FROM PUBLIC;
GRANT USAGE ON SCHEMA grigo_delivery TO grigo_runtime_api, grigo_delivery_worker;
GRANT SELECT ON grigo_delivery.active TO grigo_runtime_api;
CREATE POLICY public_release ON grigo_delivery.active FOR SELECT TO grigo_runtime_api
    USING (generation > 0 AND reopen_until IS NULL);
CREATE POLICY deliver ON grigo_delivery.active TO grigo_delivery_worker USING (true) WITH CHECK (true);
CREATE POLICY check_withdrawal ON grigo_delivery.withdrawals FOR SELECT TO grigo_delivery_worker USING (true);
GRANT SELECT ON grigo_delivery.withdrawals TO grigo_delivery_worker;
GRANT SELECT ON grigo_delivery.environment, grigo_delivery.active, grigo_delivery.receipts
    TO grigo_delivery_worker;
GRANT INSERT ON grigo_delivery.active, grigo_delivery.receipts TO grigo_delivery_worker;
GRANT UPDATE (generation, release_id, spec, digest, reopen_until, images) ON grigo_delivery.active TO grigo_delivery_worker;
-- The public API adds submissions and finds retries. It can never read the answers back.
REVOKE ALL ON SCHEMA grigo_forms FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA grigo_forms FROM PUBLIC;
GRANT USAGE ON SCHEMA grigo_forms TO grigo_runtime_api;
GRANT INSERT ON grigo_forms.submissions TO grigo_runtime_api;
GRANT SELECT (site, id, request_key, digest, created) ON grigo_forms.submissions TO grigo_runtime_api;
-- It takes and cancels bookings and shows members their own. Founders set the sessions through the management API.
REVOKE ALL ON SCHEMA grigo_booking FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA grigo_booking FROM PUBLIC;
GRANT USAGE ON SCHEMA grigo_booking TO grigo_runtime_api;
GRANT SELECT ON grigo_booking.booking_sessions TO grigo_runtime_api;
GRANT SELECT, INSERT ON grigo_booking.bookings TO grigo_runtime_api;
GRANT UPDATE (status, cancelled) ON grigo_booking.bookings TO grigo_runtime_api;
-- It stores the notice with the record. The sender (#192) gets its own role.
REVOKE ALL ON SCHEMA grigo_modules FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA grigo_modules FROM PUBLIC;
GRANT USAGE ON SCHEMA grigo_modules TO grigo_runtime_api;
GRANT INSERT ON grigo_modules.module_notices TO grigo_runtime_api;
