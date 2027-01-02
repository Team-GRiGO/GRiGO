-- Apply once as the schema owner after web_voice.sql, with writers stopped.
BEGIN;
SET LOCAL lock_timeout = '6s';
LOCK TABLE grigo.records IN ACCESS EXCLUSIVE MODE;

-- The public role reads only the items a founder shows. Keep runtime_visible in migrate_web.py the same.
ALTER POLICY runtime_public ON grigo.records USING (
    kind IN ('active', 'publication')
    OR (kind IN ('collect', 'domains', 'published-pages') AND id = 'current')
    OR (kind IN ('forms', 'customers', 'booking') AND id = 'open')
    OR (kind = 'voice' AND id IN ('open', 'config'))
    OR (kind = 'domain' AND site = 'studio')
    OR (kind = 'catalog-item' AND data::jsonb -> 'visible' = 'true'::jsonb)
);
ALTER POLICY control_delete ON grigo.records
    USING (kind IN ('job-lease', 'job-run', 'job-input', 'job-call', 'catalog-item')
        OR (kind = 'incident' AND site = '*' AND data::jsonb ->> 'status' = 'closed'));

-- web_images.sql, plus the photos of shown catalog items.
CREATE OR REPLACE VIEW grigo.published_image_digests WITH (security_barrier = true) AS
SELECT DISTINCT chosen.site, chosen.asset, pins.data::jsonb -> chosen.asset ->> 'digest' AS digest
FROM (
    -- Keep these keys in sync with packages.sitespec.IMAGE_KEYS.
    SELECT page.site, slot #>> '{}' AS asset
    FROM grigo.records AS page
    CROSS JOIN LATERAL jsonb_path_query(page.data::jsonb,
        '$[*].spec ? (@.schemaVersion == 2).blocks[*].props.** ? (@.type() == "object").keyvalue()
         ? (@.key == "image" || @.key == "images" || @.key == "backgroundImage"
            || @.key == "photo" || @.key == "avatar" || @.key == "avatars" || @.key == "logo").value[*]'
    ) AS picked(slot)
    WHERE page.kind IN ('active','published-pages') AND page.id='current'
    UNION ALL
    SELECT item.site, item.data::jsonb ->> 'image'
    FROM grigo.records AS item
    WHERE item.kind = 'catalog-item' AND item.data::jsonb -> 'visible' = 'true'::jsonb
) AS chosen
JOIN grigo.records AS pins ON pins.site=chosen.site AND pins.kind='files' AND pins.id='editor'
WHERE chosen.asset ~ '^asset_upload_[0-9a-f]{32}$'
  AND (pins.data::jsonb -> chosen.asset ->> 'digest') ~ '^[0-9a-f]{64}$'
  AND EXISTS (
      SELECT 1 FROM grigo.records a WHERE a.site=chosen.site AND a.kind='active' AND a.id='current'
  )
  AND NOT EXISTS (
      SELECT 1 FROM grigo.records hidden
      WHERE hidden.site=chosen.site AND hidden.kind='publication' AND hidden.id='reopenUntil'
        AND hidden.data::jsonb <> 'null'::jsonb
  );
COMMIT;
