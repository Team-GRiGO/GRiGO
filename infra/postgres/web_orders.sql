-- Apply once as the schema owner after web_catalog.sql, with writers stopped.
BEGIN;
SET LOCAL lock_timeout = '6s';
LOCK TABLE grigo.records IN ACCESS EXCLUSIVE MODE;

-- Adds the orders switch. Keep runtime_visible in migrate_web.py the same.
ALTER POLICY runtime_public ON grigo.records USING (
    kind IN ('active', 'publication')
    OR (kind IN ('collect', 'domains', 'published-pages') AND id = 'current')
    OR (kind IN ('forms', 'customers', 'booking', 'orders') AND id = 'open')
    OR (kind = 'voice' AND id IN ('open', 'config'))
    OR (kind = 'domain' AND site = 'studio')
    OR (kind = 'catalog-item' AND data::jsonb -> 'visible' = 'true'::jsonb)
);

-- What is left is stock minus what live orders hold (HELD in packages/orders.py).
CREATE TABLE grigo.order_stock (
    site text NOT NULL, item_id text NOT NULL, stock integer NOT NULL CHECK (stock >= 0),
    PRIMARY KEY (site, item_id)
);
CREATE TABLE grigo.orders (
    site text NOT NULL, id text NOT NULL, request_key text NOT NULL, digest text NOT NULL,
    created text NOT NULL, expires text NOT NULL, member_id text NOT NULL,
    total bigint NOT NULL CHECK (total >= 0), answers text NOT NULL CHECK (answers IS JSON),
    status text NOT NULL CHECK (status IN ('waiting','cancelled')), cancelled text,
    PRIMARY KEY (site, id), UNIQUE (site, request_key)
);
CREATE INDEX orders_held ON grigo.orders (site, status, expires);
CREATE TABLE grigo.order_items (
    site text NOT NULL, order_id text NOT NULL, position integer NOT NULL, item_id text NOT NULL,
    name text NOT NULL, price bigint NOT NULL CHECK (price >= 0), quantity integer NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (site, order_id, position),
    FOREIGN KEY (site, order_id) REFERENCES grigo.orders
);
-- The orders a founder cancelled. No foreign key: migrate_web.py writes the control tables before the orders.
CREATE TABLE grigo.order_founder_cancels (
    site text NOT NULL, id text NOT NULL,
    PRIMARY KEY (site, id)
);
GRANT SELECT, INSERT, UPDATE(stock) ON grigo.order_stock TO grigo_web_control;
GRANT SELECT ON grigo.order_stock TO grigo_web_runtime;
GRANT SELECT ON grigo.orders, grigo.order_items TO grigo_web_control;
GRANT UPDATE(status, cancelled) ON grigo.orders TO grigo_web_control;
GRANT SELECT, INSERT ON grigo.order_founder_cancels TO grigo_web_control;
GRANT SELECT ON grigo.order_founder_cancels TO grigo_web_runtime;
GRANT SELECT, INSERT, UPDATE(status, cancelled) ON grigo.orders TO grigo_web_runtime;
GRANT SELECT, INSERT ON grigo.order_items TO grigo_web_runtime;
COMMIT;
