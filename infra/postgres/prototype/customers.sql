-- Synthetic sandbox/live only. No grants to public logins by default.
CREATE SCHEMA grigo_customers;
REVOKE ALL ON SCHEMA grigo_customers FROM PUBLIC;
CREATE TABLE grigo_customers.settings (
    site text PRIMARY KEY,
    is_open boolean NOT NULL
);
REVOKE ALL ON grigo_customers.settings FROM PUBLIC;
ALTER TABLE grigo_customers.settings ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_customers.settings
    USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''));
