-- Per-person interface and Lola language (English / Spanish).
--
-- NULL means "follow the company's companies.preferred_language". The API
-- writes this only for the signed-in person's own row, scoped to their
-- company_id (app/api/settings.py: /api/settings/me/language).
--
-- Adding a nullable column takes no table rewrite and changes no existing
-- grant. Row Level Security on public.users is (re)asserted below so this
-- column is never readable across tenants through PostgREST.

ALTER TABLE public.users
    ADD COLUMN IF NOT EXISTS preferred_language TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'users_preferred_language_check'
          AND conrelid = 'public.users'::regclass
    ) THEN
        ALTER TABLE public.users
            ADD CONSTRAINT users_preferred_language_check
            CHECK (preferred_language IS NULL OR preferred_language IN ('English', 'Spanish'));
    END IF;
END
$$;

ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;

COMMENT ON COLUMN public.users.preferred_language IS
    'English or Spanish. NULL follows companies.preferred_language.';
