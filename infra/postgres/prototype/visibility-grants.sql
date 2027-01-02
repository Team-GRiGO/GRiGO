-- The runtime generation is authoritative, including after lost acknowledgements.
CREATE TABLE grigo_delivery.visibility_receipts (
    site text NOT NULL,
    request_key text NOT NULL,
    action text NOT NULL CHECK (action IN ('unpublish','reopen')),
    result jsonb NOT NULL,
    PRIMARY KEY(site, request_key)
);
REVOKE ALL ON grigo_delivery.visibility_receipts FROM PUBLIC;
ALTER TABLE grigo_delivery.visibility_receipts ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_delivery.visibility_receipts
    USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''));
GRANT USAGE ON SCHEMA grigo_delivery TO grigo_visibility_owner;
GRANT SELECT ON grigo_delivery.environment TO grigo_visibility_owner;
GRANT SELECT (site_id, generation, release_id, reopen_until, images), UPDATE (reopen_until)
    ON grigo_delivery.active TO grigo_visibility_owner;
GRANT SELECT, INSERT ON grigo_delivery.visibility_receipts TO grigo_visibility_owner;
GRANT INSERT ON grigo_delivery.withdrawals TO grigo_visibility_owner;
