-- Dedicated public route. Never grant access to upload records or draft images.
GRANT USAGE ON SCHEMA grigo_delivery TO grigo_images_public;
GRANT SELECT ON grigo_delivery.environment TO grigo_images_public;
GRANT SELECT (site_id, generation, reopen_until, images)
    ON grigo_delivery.active TO grigo_images_public;
