-- Install after customers.sql, before booking-grants.sql.
GRANT USAGE ON SCHEMA grigo_delivery, grigo_customers TO grigo_customers_public, grigo_customers_owner;
GRANT SELECT ON grigo_delivery.environment, grigo_delivery.active, grigo_customers.settings
    TO grigo_customers_public, grigo_customers_owner;
GRANT INSERT, UPDATE(is_open) ON grigo_customers.settings TO grigo_customers_owner;
