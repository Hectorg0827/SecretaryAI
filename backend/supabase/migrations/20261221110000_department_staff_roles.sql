-- Lion BI: department staff roles (warehouse, compliance, accounting).
-- Additive: keeps every role the current users_role_check already allows
-- (including staging-only finance roles where they exist) and adds three.
-- Least privilege lives in backend/app/auth/rbac.py plus the API
-- DepartmentRoleBoundary allowlist; this constraint only permits the values.
DO $staff_roles$
DECLARE
    current_definition text;
    allowed text[] := ARRAY['owner', 'manager', 'sales_rep', 'back_office', 'viewer'];
    finance_roles text[] := ARRAY['finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks'];
    staff_roles text[] := ARRAY['warehouse', 'compliance', 'accounting'];
    role_name text;
BEGIN
    SELECT pg_get_constraintdef(constraint_record.oid)
      INTO current_definition
      FROM pg_constraint AS constraint_record
      JOIN pg_class AS table_record ON table_record.oid = constraint_record.conrelid
      JOIN pg_namespace AS namespace_record ON namespace_record.oid = table_record.relnamespace
     WHERE namespace_record.nspname = 'public'
       AND table_record.relname = 'users'
       AND constraint_record.conname = 'users_role_check'
       AND constraint_record.contype = 'c';
    IF current_definition IS NULL THEN
        RAISE EXCEPTION 'Expected public.users role constraint missing; aborting staff role migration';
    END IF;

    -- Preserve finance roles only where an earlier, separately approved
    -- migration already allowed them. Never widen finance access here.
    FOREACH role_name IN ARRAY finance_roles LOOP
        IF position(quote_literal(role_name) IN current_definition) > 0 THEN
            allowed := allowed || role_name;
        END IF;
    END LOOP;
    allowed := allowed || staff_roles;

    IF EXISTS (SELECT 1 FROM public.users WHERE role <> ALL (allowed)) THEN
        RAISE EXCEPTION 'Unexpected preexisting user role; review before changing constraint';
    END IF;

    ALTER TABLE public.users DROP CONSTRAINT users_role_check;
    EXECUTE format(
        'ALTER TABLE public.users ADD CONSTRAINT users_role_check CHECK (role = ANY (%L::text[]))',
        allowed
    );
END
$staff_roles$;
