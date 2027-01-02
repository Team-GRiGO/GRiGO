-- Run once as migration owner after web_features.sql. Neither API owns this view.
BEGIN;
SET LOCAL lock_timeout = '6s';
-- The editor record contains private names and photos retained for recovery.
-- Expose only the digest of each upload used by the visible generation. The
-- API rechecks the selection in the same read-only snapshot before file I/O.
CREATE VIEW grigo.published_image_digests WITH (security_barrier = true) AS
SELECT DISTINCT page.site, chosen.asset, pins.data::jsonb -> chosen.asset ->> 'digest' AS digest
FROM grigo.records AS page
JOIN grigo.records AS pins ON pins.site=page.site AND pins.kind='files' AND pins.id='editor'
CROSS JOIN LATERAL (
    -- Lax array unwrapping handles the main page and the extra page list.
    -- Keep these keys in sync with packages.sitespec.IMAGE_KEYS.
    SELECT slot #>> '{}' AS asset
    FROM jsonb_path_query(page.data::jsonb,
        '$[*].spec ? (@.schemaVersion == 2).blocks[*].props.** ? (@.type() == "object").keyvalue()
         ? (@.key == "image" || @.key == "images" || @.key == "backgroundImage"
            || @.key == "photo" || @.key == "avatar" || @.key == "avatars" || @.key == "logo").value[*]'
    ) AS picked(slot)
) AS chosen
WHERE page.kind IN ('active','published-pages') AND page.id='current'
  AND chosen.asset ~ '^asset_upload_[0-9a-f]{32}$'
  AND (pins.data::jsonb -> chosen.asset ->> 'digest') ~ '^[0-9a-f]{64}$'
  AND EXISTS (
      SELECT 1 FROM grigo.records a WHERE a.site=page.site AND a.kind='active' AND a.id='current'
  )
  AND NOT EXISTS (
      SELECT 1 FROM grigo.records hidden
      WHERE hidden.site=page.site AND hidden.kind='publication' AND hidden.id='reopenUntil'
        AND hidden.data::jsonb <> 'null'::jsonb
  );
REVOKE ALL ON grigo.published_image_digests FROM PUBLIC;
GRANT SELECT ON grigo.published_image_digests TO grigo_web_runtime;
COMMIT;
