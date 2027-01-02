-- Run as migration owner only in a new, dedicated application database.
-- Follow with oauth.sql, web_features.sql and web_images.sql before starting either API.
-- Existing #135 schemas use only the missing migrations, never this initializer.
CREATE SCHEMA grigo;
REVOKE ALL ON SCHEMA grigo FROM PUBLIC;
CREATE TABLE grigo.records (
    site text NOT NULL, kind text NOT NULL, id text COLLATE "C" NOT NULL,
    data text NOT NULL CHECK (data IS JSON),
    PRIMARY KEY (site, kind, id)
) PARTITION BY LIST (kind);
CREATE TABLE grigo.members PARTITION OF grigo.records FOR VALUES IN ('member');
CREATE TABLE grigo.jobs PARTITION OF grigo.records FOR VALUES IN ('job');
CREATE TABLE grigo.job_keys PARTITION OF grigo.records FOR VALUES IN ('job-key');
CREATE TABLE grigo.job_prompts PARTITION OF grigo.records FOR VALUES IN ('job-prompt');
CREATE TABLE grigo.publications PARTITION OF grigo.records FOR VALUES IN ('active','publication');
CREATE TABLE grigo.other_records PARTITION OF grigo.records DEFAULT;
CREATE TABLE grigo.logins (
    site text NOT NULL, kind text NOT NULL, id text NOT NULL,
    provider text NOT NULL, value text NOT NULL, expires bigint NOT NULL,
    PRIMARY KEY(site,kind,id)
);
CREATE INDEX login_expiry ON grigo.logins(expires);
ALTER TABLE grigo.records ENABLE ROW LEVEL SECURITY;
ALTER TABLE grigo.logins ENABLE ROW LEVEL SECURITY;
CREATE POLICY owner_records ON grigo.records TO CURRENT_USER USING (true);
CREATE POLICY owner_logins ON grigo.logins TO CURRENT_USER USING (true);
CREATE POLICY control_records ON grigo.records TO grigo_web_control
    USING (kind <> 'member' OR site = 'studio');
CREATE POLICY runtime_public ON grigo.records FOR SELECT TO grigo_web_runtime
    USING (kind IN ('active','publication'));
CREATE POLICY runtime_members ON grigo.records TO grigo_web_runtime
    USING (kind='member' AND site <> 'studio');
CREATE POLICY studio_login ON grigo.logins TO grigo_web_control USING (site IN ('studio','admin'));
CREATE POLICY visitor_login ON grigo.logins TO grigo_web_runtime USING (site NOT IN ('studio','admin'));
GRANT USAGE ON SCHEMA grigo TO grigo_web_control,grigo_web_runtime;
GRANT SELECT,INSERT,UPDATE ON grigo.records TO grigo_web_control,grigo_web_runtime;
GRANT SELECT,INSERT,DELETE ON grigo.logins TO grigo_web_control,grigo_web_runtime;
