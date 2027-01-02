-- Install in each disposable runtime DB as the bootstrap owner.
CREATE SCHEMA grigo_visits;
REVOKE ALL ON SCHEMA grigo_visits FROM PUBLIC;
CREATE TABLE grigo_visits.settings (
    site text PRIMARY KEY,
    is_open boolean NOT NULL
);
CREATE TABLE grigo_visits.visits (
    site text NOT NULL,
    event_id text NOT NULL,
    day text NOT NULL,
    release_id text NOT NULL,
    visitor_id text NOT NULL,
    type text NOT NULL CHECK (type IN ('visit', 'seen', 'click')),
    block_id text,
    PRIMARY KEY (site, event_id)
);
CREATE INDEX visits_day ON grigo_visits.visits (site, day);
CREATE TABLE grigo_visits.visit_hours (
    site text NOT NULL,
    event_id text NOT NULL,
    hour integer NOT NULL CHECK (hour BETWEEN 0 AND 23),
    PRIMARY KEY (site, event_id),
    FOREIGN KEY (site, event_id) REFERENCES grigo_visits.visits
);
REVOKE ALL ON ALL TABLES IN SCHEMA grigo_visits FROM PUBLIC;
ALTER TABLE grigo_visits.visits ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_visits.visits
    USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''));
ALTER TABLE grigo_visits.settings ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_visits.settings
    USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''));
ALTER TABLE grigo_visits.visit_hours ENABLE ROW LEVEL SECURITY;
CREATE POLICY site_scope ON grigo_visits.visit_hours
    USING (site = NULLIF(current_setting('grigo.tenant_id', true), ''))
    WITH CHECK (site = NULLIF(current_setting('grigo.tenant_id', true), ''));
GRANT USAGE ON SCHEMA grigo_delivery, grigo_visits TO grigo_visits_public, grigo_visits_owner;
GRANT SELECT ON grigo_delivery.environment, grigo_delivery.active, grigo_visits.settings
    TO grigo_visits_public, grigo_visits_owner;
GRANT INSERT ON grigo_visits.visits, grigo_visits.visit_hours TO grigo_visits_public;
GRANT SELECT (site, event_id, day) ON grigo_visits.visits TO grigo_visits_public;
GRANT SELECT ON grigo_visits.visits, grigo_visits.visit_hours TO grigo_visits_owner;
GRANT INSERT, UPDATE (is_open) ON grigo_visits.settings TO grigo_visits_owner;
