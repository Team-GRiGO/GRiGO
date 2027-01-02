-- Apply once as the schema owner after web_orders.sql AND the final migrate_web check, with writers stopped.
-- migrate_web writes every site in one transaction, so it fails once these policies are on.
BEGIN;
SET LOCAL lock_timeout = '6s';
LOCK TABLE grigo.records, grigo.logins, grigo.accounts, grigo.oauth_links IN ACCESS EXCLUSIVE MODE;

-- The public role reaches one site per transaction: packages/rds.py sets grigo.tenant_id.
-- Without it nothing matches. The control role keeps its access to every site.
DO $$
DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY[
        'visits', 'visit_hours', 'submissions', 'module_notices',
        'booking_sessions', 'bookings', 'booking_founder_cancels',
        'voice_entries', 'voice_refinements', 'order_stock', 'orders', 'order_items'
    ] LOOP
        EXECUTE format('ALTER TABLE grigo.%I ENABLE ROW LEVEL SECURITY', name);
        EXECUTE format('CREATE POLICY control_sites ON grigo.%I TO grigo_web_control USING (true)', name);
        EXECUTE format($policy$CREATE POLICY site_scope ON grigo.%I TO grigo_web_runtime
            USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))$policy$, name);
    END LOOP;
END $$;

-- runtime_public stays as it is: addresses and published pages are public and looked up across sites.
ALTER POLICY runtime_members ON grigo.records USING (
    kind = 'member' AND site NOT IN ('studio','admin')
    AND site = NULLIF(current_setting('grigo.tenant_id', true), '')
);
ALTER POLICY visitor_users ON grigo.accounts USING (
    site NOT IN ('studio','admin') AND site = NULLIF(current_setting('grigo.tenant_id', true), '')
);
ALTER POLICY visitor_links ON grigo.oauth_links USING (
    site NOT IN ('studio','admin') AND site = NULLIF(current_setting('grigo.tenant_id', true), '')
);
-- Any visitor login also clears expired rows of every site, so a quiet site keeps none.
-- DELETE needs them readable too: until then an expired row shows its hashes and member ID, never a live login.
ALTER POLICY visitor_login ON grigo.logins USING (
    site NOT IN ('studio','admin') AND kind IN ('state','session')
    AND (site = NULLIF(current_setting('grigo.tenant_id', true), '') OR expires <= extract(epoch FROM now()))
) WITH CHECK (
    site NOT IN ('studio','admin') AND kind IN ('state','session')
    AND site = NULLIF(current_setting('grigo.tenant_id', true), '')
);
COMMIT;
