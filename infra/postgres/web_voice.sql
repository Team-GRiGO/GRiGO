-- Apply once as the schema owner after web_features.sql and web_images.sql, with writers stopped.
-- Safe incremental migration for databases that already applied web_features.sql.
BEGIN;
SET LOCAL lock_timeout = '6s';
LOCK TABLE grigo.records IN ACCESS EXCLUSIVE MODE;

ALTER POLICY runtime_public ON grigo.records USING (
    kind IN ('active', 'publication')
    OR (kind IN ('collect', 'domains', 'published-pages') AND id = 'current')
    OR (kind IN ('forms', 'customers', 'booking') AND id = 'open')
    OR (kind = 'voice' AND id IN ('open', 'config'))
    OR (kind = 'domain' AND site = 'studio')
);

CREATE TABLE grigo.voice_entries (
    site text NOT NULL, id text NOT NULL, request_key text NOT NULL, digest text NOT NULL,
    created text NOT NULL, release_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('review','survey')),
    member_id text, voice_version text NOT NULL, survey_version text,
    config text NOT NULL CHECK (config IS JSON),
    payload text NOT NULL CHECK (payload IS JSON),
    moderation text NOT NULL CHECK (moderation IN ('pending','approved','hidden')),
    PRIMARY KEY (site, id), UNIQUE (site, request_key)
);
CREATE INDEX voice_entries_received ON grigo.voice_entries (site, created, id);
CREATE INDEX voice_entries_summary
    ON grigo.voice_entries (site, release_id, voice_version, survey_version, kind, moderation);
CREATE TABLE grigo.voice_refinements (
    site text NOT NULL, entry_id text NOT NULL,
    status text NOT NULL CHECK (status IN ('ready','needs_review','failed')),
    redacted_summary text NOT NULL, rating integer CHECK (rating BETWEEN 1 AND 5),
    normalized_choices text NOT NULL CHECK (normalized_choices IS JSON),
    pii_masked integer NOT NULL CHECK (pii_masked IN (0,1)), updated text NOT NULL,
    PRIMARY KEY (site, entry_id),
    FOREIGN KEY (site, entry_id) REFERENCES grigo.voice_entries
);
GRANT SELECT, UPDATE(moderation) ON grigo.voice_entries TO grigo_web_control;
-- Retry and daily limits require metadata only. Never return raw payloads to runtime.
GRANT SELECT(site,id,created,request_key,digest,release_id,kind), INSERT
    ON grigo.voice_entries TO grigo_web_runtime;
GRANT SELECT, UPDATE(status,redacted_summary,updated) ON grigo.voice_refinements TO grigo_web_control;
GRANT SELECT(site,entry_id,status), INSERT ON grigo.voice_refinements TO grigo_web_runtime;
COMMIT;
