-- Old drafts never expired: the nightly clean-up sets status = 'expired', and
-- this check refused that value, so the clean-up failed without a word.
DO $$
DECLARE
    old_check text;
BEGIN
    FOR old_check IN
        SELECT conname FROM pg_catalog.pg_constraint
        WHERE conrelid = 'public.drafts'::regclass AND contype = 'c'
          AND pg_get_constraintdef(oid) LIKE '%status%' AND pg_get_constraintdef(oid) LIKE '%edited_and_approved%'
    LOOP
        EXECUTE format('ALTER TABLE public.drafts DROP CONSTRAINT %I', old_check);
    END LOOP;
END
$$;

ALTER TABLE public.drafts ADD CONSTRAINT drafts_status_check
    CHECK (status IN ('pending', 'approved', 'rejected', 'edited_and_approved', 'expired'));
