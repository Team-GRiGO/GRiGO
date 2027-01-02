-- Run with psql -X -v ON_ERROR_STOP=1 -f infra/postgres/oauth.sql.
-- Keep the transaction here so even clients continuing after an error abort.
BEGIN;
LOCK TABLE grigo.logins, grigo.records IN ACCESS EXCLUSIVE MODE;
CREATE TABLE grigo.accounts (
    site text NOT NULL,
    user_id text NOT NULL CHECK (user_id <> ''),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (site,user_id)
);
CREATE TABLE grigo.oauth_links (
    site text NOT NULL,
    subject_key text NOT NULL CHECK (subject_key ~ '^[0-9a-f]{64}$'),
    user_id text NOT NULL,
    provider text CHECK (provider IN ('google','kakao','naver')),
    PRIMARY KEY (site,subject_key),
    FOREIGN KEY (site,user_id) REFERENCES grigo.accounts
);
-- Old subject keys cannot be reversed. Bind the provider only on verified login.
-- This migration targets the empty application DB prepared by #135.
-- Abort rather than replacing any login state from a running application.
DO $$
BEGIN
 IF EXISTS (SELECT FROM grigo.logins) OR EXISTS (SELECT FROM grigo.records WHERE kind='member') THEN
   RAISE EXCEPTION 'Run before importing identities';
 END IF;
END $$;
ALTER TABLE grigo.logins RENAME TO pre_import_logins;
REVOKE ALL ON grigo.pre_import_logins FROM grigo_web_control,grigo_web_runtime;
ALTER INDEX grigo.login_expiry RENAME TO pre_import_expiry;
ALTER TABLE grigo.pre_import_logins RENAME CONSTRAINT logins_pkey TO pre_import_logins_pkey;
CREATE TABLE grigo.logins (
    site text NOT NULL, kind text NOT NULL, id text NOT NULL,
    provider text NOT NULL, value text NOT NULL, expires bigint NOT NULL,
    PRIMARY KEY(site,kind,id)
) PARTITION BY LIST (kind);
CREATE TABLE grigo.oauth_states PARTITION OF grigo.logins FOR VALUES IN ('state');
CREATE TABLE grigo.sessions PARTITION OF grigo.logins FOR VALUES IN ('session');
CREATE TABLE grigo.admin_attempts PARTITION OF grigo.logins FOR VALUES IN ('attempt');
CREATE INDEX login_expiry ON grigo.logins(expires);
ALTER TABLE grigo.logins ENABLE ROW LEVEL SECURITY;
CREATE POLICY owner_logins ON grigo.logins TO CURRENT_USER USING (true);
CREATE POLICY studio_login ON grigo.logins TO grigo_web_control USING (site IN ('studio','admin'));
CREATE POLICY visitor_login ON grigo.logins TO grigo_web_runtime USING (site NOT IN ('studio','admin'));
GRANT SELECT,INSERT,DELETE ON grigo.logins TO grigo_web_control,grigo_web_runtime;
ALTER TABLE grigo.accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE grigo.oauth_links ENABLE ROW LEVEL SECURITY;
CREATE POLICY backfill_users ON grigo.accounts TO CURRENT_USER USING (true);
CREATE POLICY backfill_links ON grigo.oauth_links TO CURRENT_USER USING (true);
CREATE POLICY studio_users ON grigo.accounts TO grigo_web_control USING (site='studio');
CREATE POLICY visitor_users ON grigo.accounts TO grigo_web_runtime USING (site<>'studio');
CREATE POLICY studio_links ON grigo.oauth_links TO grigo_web_control USING (site='studio');
CREATE POLICY visitor_links ON grigo.oauth_links TO grigo_web_runtime USING (site<>'studio');
GRANT SELECT,INSERT ON grigo.accounts,grigo.oauth_links TO grigo_web_control,grigo_web_runtime;
GRANT UPDATE(provider) ON grigo.oauth_links TO grigo_web_control,grigo_web_runtime;
COMMIT;
