-- Disposable split databases only. Apply after runtime.sql and customers.sql
-- as the schema owner, never through the API logins.
CREATE TABLE grigo_booking.settings (
    site text PRIMARY KEY,
    is_open boolean NOT NULL
);
CREATE TABLE grigo_booking.session_keys (
    site text NOT NULL,
    request_key text NOT NULL,
    digest text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    result jsonb NOT NULL,
    PRIMARY KEY (site, request_key)
);
ALTER TABLE grigo_booking.settings ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_booking.settings
    USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''));
ALTER TABLE grigo_booking.session_keys ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_booking.session_keys
    USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''));

-- Seat counts must include reservations made by other members. Explicit site
-- filters also apply when the view owner is not subject to the table policy.
CREATE VIEW grigo_booking.seats WITH (security_barrier = true) AS
    SELECT site, session_id, count(*) AS booked
    FROM grigo_booking.bookings
    WHERE site = NULLIF(current_setting('grigo.tenant_id', true), '')
        AND status = 'confirmed'
    GROUP BY site, session_id;

-- The login switch only needs a yes/no answer for this tenant. It must not
-- need SELECT on the reservation, membership, or session details.
CREATE VIEW grigo_booking.login_required WITH (security_barrier = true) AS
    SELECT EXISTS (
        SELECT 1 FROM grigo_booking.settings
        WHERE site = NULLIF(current_setting('grigo.tenant_id', true), '') AND is_open
    ) OR EXISTS (
        SELECT 1 FROM grigo_booking.bookings b
        JOIN grigo_booking.booking_sessions s ON s.site = b.site AND s.id = b.session_id
        WHERE b.site = NULLIF(current_setting('grigo.tenant_id', true), '')
            AND b.status = 'confirmed' AND s.starts::timestamptz > statement_timestamp()
    ) AS required;

REVOKE ALL ON SCHEMA grigo_booking FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA grigo_booking FROM PUBLIC;
GRANT USAGE ON SCHEMA grigo_booking, grigo_customers, grigo_delivery
    TO grigo_booking_owner, grigo_booking_public;
GRANT SELECT ON grigo_delivery.environment, grigo_customers.settings,
    grigo_booking.settings, grigo_booking.booking_sessions, grigo_booking.seats
    TO grigo_booking_owner, grigo_booking_public;
GRANT SELECT ON grigo_delivery.active TO grigo_booking_public;
GRANT INSERT, UPDATE (is_open) ON grigo_booking.settings TO grigo_booking_owner;
GRANT SELECT, INSERT ON grigo_booking.session_keys TO grigo_booking_owner;
GRANT INSERT, UPDATE (title, starts, ends, closes, cancel_until, capacity, open)
    ON grigo_booking.booking_sessions TO grigo_booking_owner;
GRANT SELECT (site, id, created, session_id, status, cancelled, session, answers)
    ON grigo_booking.bookings TO grigo_booking_owner;

-- Tenant RLS from runtime.sql is still required. On the visitor connection
-- additionally restrict rows to the member authenticated by the HTTP layer.
CREATE POLICY booking_member ON grigo_booking.bookings AS RESTRICTIVE TO grigo_booking_public
    USING (member_id = NULLIF(current_setting('grigo.booking_member', true), ''))
    WITH CHECK (member_id = NULLIF(current_setting('grigo.booking_member', true), ''));
CREATE POLICY confirm_only ON grigo_booking.bookings AS RESTRICTIVE
    FOR INSERT TO grigo_booking_public WITH CHECK (status = 'confirmed' AND cancelled IS NULL);
CREATE POLICY cancel_only ON grigo_booking.bookings AS RESTRICTIVE
    FOR UPDATE TO grigo_booking_public USING (status = 'confirmed')
    WITH CHECK (status = 'cancelled' AND cancelled IS NOT NULL);
GRANT SELECT, INSERT, UPDATE (status, cancelled) ON grigo_booking.bookings TO grigo_booking_public;
GRANT USAGE ON SCHEMA grigo_modules TO grigo_booking_public;
GRANT INSERT ON grigo_modules.module_notices TO grigo_booking_public;
CREATE POLICY booking_notices_only ON grigo_modules.module_notices AS RESTRICTIVE
    FOR INSERT TO grigo_booking_public WITH CHECK (module = 'booking' AND state = 'waiting' AND attempt = 0);

DO $$
BEGIN
    IF to_regrole('grigo_customers_owner') IS NOT NULL THEN
        GRANT USAGE ON SCHEMA grigo_booking TO grigo_customers_owner;
        GRANT SELECT ON grigo_booking.login_required TO grigo_customers_owner;
    END IF;
END $$;
