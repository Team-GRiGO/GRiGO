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
    reopen_until double precision,
    images jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(images) = 'object'),
    CHECK ((generation = 0 AND release_id IS NULL AND spec IS NULL AND digest IS NULL)
        OR (generation > 0 AND release_id IS NOT NULL AND spec IS NOT NULL AND digest IS NOT NULL))
);
-- Feature-specific roles may only see their current tenant. The worker and
-- legacy read role have their own explicit policies in runtime-grants.sql.
ALTER TABLE grigo_delivery.active ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_delivery.active
    USING (site_id = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site_id = NULLIF(current_setting('grigo.tenant_id', true), ''));
-- A stop and its pending request are fenced in the same target transaction.
-- No customer data or content is needed to prevent a late worker from reopening.
CREATE TABLE grigo_delivery.withdrawals (
    site_id text NOT NULL,
    request_id text NOT NULL,
    PRIMARY KEY(site_id, request_id)
);
ALTER TABLE grigo_delivery.withdrawals ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_delivery.withdrawals
    USING (site_id = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site_id = NULLIF(current_setting('grigo.tenant_id', true), ''));
CREATE TABLE grigo_delivery.receipts (
    request_id text PRIMARY KEY,
    digest text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$')
);
-- packages/forms.py. Rows of other sites stay hidden even from a direct query.
CREATE SCHEMA grigo_forms;
-- Independent of publication history. No row means closed.
CREATE TABLE grigo_forms.settings (
    site text PRIMARY KEY,
    is_open boolean NOT NULL
);
ALTER TABLE grigo_forms.settings ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_forms.settings
    USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''));
CREATE TABLE grigo_forms.submissions (
    site text NOT NULL,
    id text NOT NULL,
    request_key text NOT NULL,
    digest text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    created text NOT NULL,
    release_id text NOT NULL,
    form text NOT NULL,
    answers text NOT NULL,
    member_id text,
    status text NOT NULL,
    PRIMARY KEY (site, id),
    UNIQUE (site, request_key)
);
-- packages/booking.py. SQLite takes one writer at a time. With many, lock the booking_sessions row before counting seats.
CREATE SCHEMA grigo_booking;
CREATE TABLE grigo_booking.booking_sessions (
    site text NOT NULL,
    id text NOT NULL,
    title text NOT NULL,
    starts text NOT NULL,
    ends text NOT NULL,
    closes text NOT NULL,
    cancel_until text NOT NULL,
    capacity integer NOT NULL CHECK (capacity > 0),
    open integer NOT NULL CHECK (open IN (0, 1)),
    PRIMARY KEY (site, id)
);
CREATE TABLE grigo_booking.bookings (
    site text NOT NULL,
    id text NOT NULL,
    request_key text NOT NULL,
    digest text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    created text NOT NULL,
    session_id text NOT NULL,
    member_id text NOT NULL,
    session text NOT NULL,
    answers text NOT NULL,
    status text NOT NULL CHECK (status IN ('confirmed', 'cancelled')),
    cancelled text,
    PRIMARY KEY (site, id),
    UNIQUE (site, request_key),
    FOREIGN KEY (site, session_id) REFERENCES grigo_booking.booking_sessions (site, id)
);
CREATE INDEX bookings_session ON grigo_booking.bookings (site, session_id, status);
CREATE UNIQUE INDEX bookings_one_seat ON grigo_booking.bookings (site, session_id, member_id) WHERE status = 'confirmed';
ALTER TABLE grigo_booking.booking_sessions ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_booking.booking_sessions
    USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''));
ALTER TABLE grigo_booking.bookings ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_booking.bookings
    USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''));
-- packages/modules.py, shared by every module. record_id is an id in the module's own table.
CREATE SCHEMA grigo_modules;
CREATE TABLE grigo_modules.module_notices (
    site text NOT NULL,
    module text NOT NULL,
    record_id text NOT NULL,
    created text NOT NULL,
    state text NOT NULL CHECK (state IN ('waiting', 'sending', 'sent')),
    attempt integer NOT NULL CHECK (attempt >= 0),
    PRIMARY KEY (site, module, record_id)
);
ALTER TABLE grigo_modules.module_notices ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_modules.module_notices
    USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''));
ALTER TABLE grigo_forms.submissions ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_forms.submissions
    USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''));
