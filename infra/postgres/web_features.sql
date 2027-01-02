-- Apply once, as the schema owner after web.sql and oauth.sql, with writers stopped.
-- Existing empty #135 databases can take this migration without rebuilding grigo.
BEGIN;
SET LOCAL lock_timeout = '6s';
LOCK TABLE grigo.records, grigo.logins IN ACCESS EXCLUSIVE MODE;

-- Older initializers inherited the database locale. Prefix ranges such as
-- job-call [job:, job;) require byte ordering in every records partition.
DO $$
BEGIN
    IF (SELECT attcollation FROM pg_attribute
        WHERE attrelid = 'grigo.records'::regclass AND attname = 'id') <> 'pg_catalog."C"'::regcollation THEN
        ALTER TABLE grigo.records ALTER COLUMN id TYPE text COLLATE "C";
    END IF;
END $$;

CREATE INDEX records_kind ON grigo.records (kind);
-- The broad control_records policy already applies to DELETE. An additional
-- permissive policy would not narrow it. Only transient job rows and expired
-- incident history are removed by the application.
CREATE POLICY control_delete ON grigo.records AS RESTRICTIVE FOR DELETE TO grigo_web_control
    USING (kind IN ('job-lease', 'job-run', 'job-input', 'job-call')
        OR (kind = 'incident' AND site = '*' AND data::jsonb ->> 'status' = 'closed'));
GRANT DELETE ON grigo.records TO grigo_web_control;
ALTER POLICY runtime_public ON grigo.records USING (
    kind IN ('active', 'publication')
    OR (kind IN ('collect', 'domains', 'published-pages') AND id = 'current')
    OR (kind IN ('forms', 'customers', 'booking') AND id = 'open')
    OR (kind = 'domain' AND site = 'studio')
);

-- The operator interface already has its own flow, separate from social login.
ALTER POLICY runtime_members ON grigo.records
    USING (kind = 'member' AND site NOT IN ('studio','admin'));
ALTER POLICY visitor_users ON grigo.accounts USING (site NOT IN ('studio','admin'));
ALTER POLICY visitor_links ON grigo.oauth_links USING (site NOT IN ('studio','admin'));
CREATE TABLE grigo.operator_sessions PARTITION OF grigo.logins
    FOR VALUES IN ('cognito-flow', 'cognito-session', 'cognito-mfa');
ALTER TABLE grigo.operator_sessions ADD CHECK (site = 'admin');
CREATE TABLE grigo.conversion_landings PARTITION OF grigo.logins
    FOR VALUES IN ('landing');
ALTER TABLE grigo.conversion_landings ADD CHECK (site = 'studio');
ALTER POLICY visitor_login ON grigo.logins
    USING (site NOT IN ('studio','admin') AND kind IN ('state','session'));
CREATE POLICY operator_activity ON grigo.logins AS RESTRICTIVE FOR UPDATE TO grigo_web_control
    USING (site = 'admin' AND kind = 'cognito-session');
GRANT UPDATE(value) ON grigo.logins TO grigo_web_control;

CREATE TABLE grigo.visits (
    site text NOT NULL, event_id text NOT NULL, day text NOT NULL, release_id text NOT NULL,
    visitor_id text NOT NULL, type text NOT NULL, block_id text,
    PRIMARY KEY (site, event_id)
);
CREATE INDEX visits_day ON grigo.visits (site, day);
CREATE TABLE grigo.visit_hours (
    site text NOT NULL, event_id text NOT NULL, hour integer NOT NULL CHECK (hour BETWEEN 0 AND 23),
    PRIMARY KEY (site, event_id),
    FOREIGN KEY (site, event_id) REFERENCES grigo.visits
);
CREATE TABLE grigo.visit_paths (
    site text NOT NULL, event_id text NOT NULL, visit_id text NOT NULL,
    seq integer NOT NULL CHECK (seq BETWEEN 0 AND 100000), device text NOT NULL, source text NOT NULL,
    PRIMARY KEY (site, event_id),
    FOREIGN KEY (site, event_id) REFERENCES grigo.visits
);
CREATE TABLE grigo.visit_audience (
    site text NOT NULL, event_id text NOT NULL, audience text NOT NULL,
    PRIMARY KEY (site, event_id),
    FOREIGN KEY (site, event_id) REFERENCES grigo.visits
);
GRANT SELECT ON grigo.visits, grigo.visit_hours, grigo.visit_paths, grigo.visit_audience TO grigo_web_control;
GRANT SELECT, INSERT ON grigo.visits, grigo.visit_hours, grigo.visit_paths, grigo.visit_audience TO grigo_web_runtime;

CREATE TABLE grigo.submissions (
    site text NOT NULL, id text NOT NULL, request_key text NOT NULL, digest text NOT NULL,
    created text NOT NULL, release_id text NOT NULL, form text NOT NULL CHECK (form IS JSON),
    answers text NOT NULL CHECK (answers IS JSON), member_id text, status text NOT NULL,
    PRIMARY KEY (site, id), UNIQUE (site, request_key)
);
CREATE INDEX submissions_received ON grigo.submissions (site, created, id);
GRANT SELECT, UPDATE(status) ON grigo.submissions TO grigo_web_control;
-- Retry and daily limits require metadata only. Never return earlier answers to runtime.
GRANT SELECT(site,id,created,request_key,digest), INSERT ON grigo.submissions TO grigo_web_runtime;

CREATE TABLE grigo.module_notices (
    site text NOT NULL, module text NOT NULL, record_id text NOT NULL, created text NOT NULL,
    state text NOT NULL CHECK (state IN ('waiting','sending','sent')),
    attempt integer NOT NULL CHECK (attempt >= 0), PRIMARY KEY (site,module,record_id)
);
GRANT SELECT, UPDATE(state,attempt) ON grigo.module_notices TO grigo_web_control;
GRANT INSERT ON grigo.module_notices TO grigo_web_runtime;

CREATE TABLE grigo.booking_sessions (
    site text NOT NULL, id text NOT NULL, title text NOT NULL, starts text NOT NULL,
    ends text NOT NULL, closes text NOT NULL, cancel_until text NOT NULL,
    capacity integer NOT NULL CHECK (capacity > 0), open integer NOT NULL CHECK (open IN (0,1)),
    PRIMARY KEY (site,id)
);
CREATE TABLE grigo.bookings (
    site text NOT NULL, id text NOT NULL, request_key text NOT NULL, digest text NOT NULL,
    created text NOT NULL, session_id text NOT NULL, member_id text NOT NULL,
    session text NOT NULL CHECK (session IS JSON), answers text NOT NULL CHECK (answers IS JSON),
    status text NOT NULL CHECK (status IN ('confirmed','cancelled')), cancelled text,
    PRIMARY KEY (site,id), UNIQUE (site,request_key),
    FOREIGN KEY (site,session_id) REFERENCES grigo.booking_sessions DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE grigo.booking_founder_cancels (
    site text NOT NULL, id text NOT NULL,
    PRIMARY KEY (site, id)
);
CREATE INDEX bookings_session ON grigo.bookings (site,session_id,status);
CREATE UNIQUE INDEX bookings_one_seat ON grigo.bookings (site,session_id,member_id) WHERE status = 'confirmed';
GRANT SELECT, INSERT, UPDATE(title, starts, ends, closes, cancel_until, capacity, open)
    ON grigo.booking_sessions TO grigo_web_control;
GRANT SELECT ON grigo.booking_sessions TO grigo_web_runtime;
GRANT SELECT, UPDATE(status,cancelled) ON grigo.bookings TO grigo_web_control;
GRANT SELECT, INSERT, UPDATE(status,cancelled) ON grigo.bookings TO grigo_web_runtime;
GRANT SELECT, INSERT ON grigo.booking_founder_cancels TO grigo_web_control;
GRANT SELECT ON grigo.booking_founder_cancels TO grigo_web_runtime;
COMMIT;
