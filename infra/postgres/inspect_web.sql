-- Run with psql -X -v ON_ERROR_STOP=1. No session, identity or event values.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '5s';
SET LOCAL lock_timeout = '1s';
SET LOCAL row_security = off;
DO $$
BEGIN
 IF current_database() <> 'grigo_web' THEN
    RAISE EXCEPTION 'Expected grigo_web';
 END IF;
 IF NOT EXISTS (SELECT FROM pg_namespace WHERE nspname = 'grigo' AND nspowner = current_user::regrole) THEN
    RAISE EXCEPTION 'Inspect as grigo schema owner';
 END IF;
END $$;
SELECT current_database(), current_setting('transaction_read_only') AS read_only;
SELECT relname, relkind, relrowsecurity FROM pg_class
 WHERE relnamespace = 'grigo'::regnamespace AND relkind IN ('r','p') AND NOT relispartition
 ORDER BY relname;
-- Count partition parents once. Missing objects are visible in the inventory above.
SELECT format('SELECT %L AS relation, count(*) AS rows FROM grigo.%I', relname, relname)
 FROM pg_class WHERE relnamespace = 'grigo'::regnamespace
 AND relkind IN ('r','p') AND NOT relispartition ORDER BY relname
\gexec
SELECT policyname, qual FROM pg_policies WHERE schemaname='grigo'
 AND policyname IN ('runtime_public','studio_login','visitor_login') ORDER BY policyname;
SELECT grantee,table_name,string_agg(privilege_type,',' ORDER BY privilege_type) AS grants
 FROM information_schema.role_table_grants
 WHERE table_schema='grigo' AND grantee IN ('grigo_web_control','grigo_web_runtime')
 GROUP BY 1,2 ORDER BY 1,2;
ROLLBACK;
