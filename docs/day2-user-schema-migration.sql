-- Migration for databases created using the original Day 1 schema.
-- Existing user creation timestamps are backfilled at migration time.

BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_type
        WHERE typname = 'userrole'
        AND typnamespace = 'public'::regnamespace
    ) THEN
        CREATE TYPE public.userrole AS ENUM ('CUSTOMER', 'ADMIN');
    END IF;
END
$$;

ALTER TABLE users
    ALTER COLUMN email TYPE VARCHAR(320);

ALTER TABLE users
    ALTER COLUMN role TYPE public.userrole
    USING UPPER(role::text)::public.userrole;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS created_at
    TIMESTAMPTZ NOT NULL DEFAULT NOW();

COMMIT;