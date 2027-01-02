-- Local disposable sandbox/live only. Apply as the runtime schema owner after
-- runtime.sql, runtime-grants.sql and the optional visibility-grants.sql.
CREATE TABLE grigo_delivery.navigation (
    site_id text PRIMARY KEY REFERENCES grigo_delivery.active(site_id),
    generation integer NOT NULL CHECK (generation > 0),
    pages jsonb NOT NULL CHECK (jsonb_typeof(pages) = 'array' AND jsonb_array_length(pages) <= 12)
);
CREATE TABLE grigo_delivery.addresses (
    slug text PRIMARY KEY,
    site_id text NOT NULL REFERENCES grigo_delivery.active(site_id)
);
CREATE INDEX delivery_site_aliases ON grigo_delivery.addresses (site_id);
ALTER TABLE grigo_delivery.navigation ENABLE ROW LEVEL SECURITY;
ALTER TABLE grigo_delivery.addresses ENABLE ROW LEVEL SECURITY;
CREATE POLICY deliver ON grigo_delivery.navigation TO grigo_delivery_worker USING (true) WITH CHECK (true);
CREATE POLICY deliver ON grigo_delivery.addresses TO grigo_delivery_worker USING (true) WITH CHECK (true);
CREATE POLICY one_address ON grigo_delivery.addresses FOR SELECT TO grigo_delivery_public
    USING ('host:' || slug = current_setting('grigo.tenant_id', true));

-- A closed site returns a maintenance marker, never its unpublished JSON.
-- The generation join prevents a legacy single-page event from inheriting
-- navigation from an older publication. Enforce the tenant even as view owner.
CREATE VIEW grigo_delivery.public_page WITH (security_barrier=true) AS
    SELECT a.site_id, a.reopen_until IS NOT NULL AS closed,
        CASE WHEN a.reopen_until IS NULL THEN a.release_id END AS release_id,
        CASE WHEN a.reopen_until IS NULL THEN a.spec END AS spec,
        CASE WHEN a.reopen_until IS NULL THEN coalesce(n.pages, '[]'::jsonb) END AS pages
    FROM grigo_delivery.active a LEFT JOIN grigo_delivery.navigation n
        ON n.site_id=a.site_id AND n.generation=a.generation
    WHERE a.site_id=NULLIF(current_setting('grigo.tenant_id', true), '')
        AND (a.generation>0 OR a.reopen_until IS NOT NULL);
REVOKE ALL ON grigo_delivery.navigation, grigo_delivery.addresses, grigo_delivery.public_page FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE (generation,pages) ON grigo_delivery.navigation TO grigo_delivery_worker;
GRANT SELECT, INSERT ON grigo_delivery.addresses TO grigo_delivery_worker;
GRANT USAGE ON SCHEMA grigo_delivery TO grigo_delivery_public;
GRANT SELECT ON grigo_delivery.environment, grigo_delivery.addresses, grigo_delivery.public_page
    TO grigo_delivery_public;

-- A signed-in owner can reopen under a new or existing address but can
-- never transfer ownership or inspect another site's aliases.
DO $$
BEGIN
    IF to_regrole('grigo_visibility_owner') IS NOT NULL THEN
        CREATE POLICY reopen ON grigo_delivery.addresses TO grigo_visibility_owner
            USING (site_id=NULLIF(current_setting('grigo.tenant_id', true), ''))
            WITH CHECK (site_id=NULLIF(current_setting('grigo.tenant_id', true), ''));
        GRANT SELECT, INSERT ON grigo_delivery.addresses TO grigo_visibility_owner;
    END IF;
END $$;
