-- When a person proved they can open the mailbox they signed up with.
-- Accounts that already exist keep working as confirmed.
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS email_verified_at TIMESTAMPTZ;
UPDATE public.users SET email_verified_at = COALESCE(created_at, now()) WHERE email_verified_at IS NULL;
