-- Disposable split DB only. Use separate, non-owner, NOSUPERUSER NOBYPASSRLS roles per target.
-- Apply after runtime.sql. No access to public mock records or other modules.
REVOKE ALL ON TABLE grigo_forms.settings, grigo_forms.submissions FROM PUBLIC;
GRANT USAGE ON SCHEMA grigo_delivery, grigo_forms TO grigo_forms_public, grigo_forms_owner;
GRANT SELECT ON grigo_delivery.environment, grigo_delivery.active, grigo_forms.settings
    TO grigo_forms_public, grigo_forms_owner;

GRANT INSERT ON grigo_forms.submissions TO grigo_forms_public;
GRANT SELECT (site, id, request_key, digest, created) ON grigo_forms.submissions TO grigo_forms_public;
GRANT USAGE ON SCHEMA grigo_modules TO grigo_forms_public;
GRANT INSERT ON grigo_modules.module_notices TO grigo_forms_public;
CREATE POLICY form_notices_only ON grigo_modules.module_notices AS RESTRICTIVE
    FOR INSERT TO grigo_forms_public WITH CHECK (module = 'forms' AND state = 'waiting' AND attempt = 0);

GRANT INSERT, UPDATE (is_open) ON grigo_forms.settings TO grigo_forms_owner;
GRANT SELECT (site, id, created, release_id, status, form, answers) ON grigo_forms.submissions TO grigo_forms_owner;
