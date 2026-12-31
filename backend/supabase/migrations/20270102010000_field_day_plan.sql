-- Field sales: a monthly goal for each rep, and the stops a rep chose for the day.
-- Additive only: the same table accepts two more kinds. Safe to run twice.
BEGIN;
ALTER TABLE public.field_settings DROP CONSTRAINT IF EXISTS field_settings_kind_check;
ALTER TABLE public.field_settings ADD CONSTRAINT field_settings_kind_check
    CHECK (kind IN ('team','license','product','goal','plan'));
COMMIT;
