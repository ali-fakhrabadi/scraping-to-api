-- The crawls connect as `crawler`, which can write rows but not change, empty or drop tables.
-- The schema stays with the role that runs the migrations.
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'crawler') THEN
        GRANT USAGE ON SCHEMA public TO crawler;
        GRANT SELECT, INSERT, UPDATE ON crawl_runs, books, authors, quotes, validation_errors
            TO crawler;
        GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO crawler;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE ON TABLES TO crawler;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE ON SEQUENCES TO crawler;
    ELSE
        -- Without the role the crawls cannot log in, and this migration would not run again.
        RAISE EXCEPTION 'role "crawler" does not exist'
            USING HINT = 'Run deploy/postgres/initdb/20-create-crawler-role.sh first (README, Upgrading).';
    END IF;
END
$$;
