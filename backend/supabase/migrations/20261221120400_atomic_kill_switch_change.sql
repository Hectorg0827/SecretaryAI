-- Kill-switch changes and their audit record commit together or not at all.
-- Called by the API (service role) through PostgREST RPC. A failed audit
-- insert rolls back the state change, so a restart can never take effect
-- silently or without a record.

CREATE OR REPLACE FUNCTION public.change_automation_control(
    p_company_id UUID,
    p_actor_id UUID,
    p_actor_role TEXT,
    p_paused BOOLEAN DEFAULT NULL,
    p_allow_manager_toggle BOOLEAN DEFAULT NULL,
    p_reason TEXT DEFAULT NULL
) RETURNS JSONB
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public, pg_temp
AS $fn$
DECLARE
    v_row public.automation_controls%ROWTYPE;
    v_action TEXT;
    v_reason TEXT := nullif(btrim(coalesce(p_reason, '')), '');
BEGIN
    IF p_company_id IS NULL OR p_actor_id IS NULL THEN
        RAISE EXCEPTION 'company and actor are required' USING ERRCODE = '22023';
    END IF;
    IF p_actor_role NOT IN ('owner', 'manager') THEN
        RAISE EXCEPTION 'only an owner or manager may change automation' USING ERRCODE = '42501';
    END IF;
    IF (p_paused IS NULL) = (p_allow_manager_toggle IS NULL) THEN
        RAISE EXCEPTION 'change exactly one setting' USING ERRCODE = '22023';
    END IF;
    IF v_reason IS NOT NULL AND char_length(v_reason) > 500 THEN
        v_reason := left(v_reason, 500);
    END IF;

    -- Serialize changes per company and re-check permission under the lock.
    INSERT INTO public.automation_controls (company_id) VALUES (p_company_id)
        ON CONFLICT (company_id) DO NOTHING;
    SELECT * INTO v_row FROM public.automation_controls
     WHERE company_id = p_company_id FOR UPDATE;

    IF p_allow_manager_toggle IS NOT NULL THEN
        IF p_actor_role <> 'owner' THEN
            RAISE EXCEPTION 'only the owner may change manager access' USING ERRCODE = '42501';
        END IF;
        UPDATE public.automation_controls
           SET allow_manager_toggle = p_allow_manager_toggle
         WHERE company_id = p_company_id
        RETURNING * INTO v_row;
        v_action := 'automation_manager_toggle_changed';
    ELSE
        IF p_actor_role = 'manager' AND NOT v_row.allow_manager_toggle THEN
            RAISE EXCEPTION 'the owner has not allowed managers to do this' USING ERRCODE = '42501';
        END IF;
        UPDATE public.automation_controls
           SET paused = p_paused, reason = v_reason, changed_by = p_actor_id,
               changed_by_role = p_actor_role, changed_at = now()
         WHERE company_id = p_company_id
        RETURNING * INTO v_row;
        v_action := CASE WHEN p_paused THEN 'automation_paused' ELSE 'automation_resumed' END;
    END IF;

    INSERT INTO public.action_log (company_id, actor, action_type, autonomy_level,
                                   description, data_involved, status, reason)
    VALUES (p_company_id, p_actor_id::text, v_action, 'control',
            p_actor_id::text || ' → ' || v_action,
            pg_catalog.jsonb_build_object('role', p_actor_role,
                                          'allow_manager_toggle', v_row.allow_manager_toggle),
            'executed', v_reason);

    RETURN pg_catalog.jsonb_build_object(
        'paused', v_row.paused, 'reason', v_row.reason,
        'changed_by', v_row.changed_by, 'changed_at', v_row.changed_at,
        'allow_manager_toggle', v_row.allow_manager_toggle);
END
$fn$;

REVOKE EXECUTE ON FUNCTION public.change_automation_control(UUID, UUID, TEXT, BOOLEAN, BOOLEAN, TEXT) FROM PUBLIC;
DO $exec$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'anon') THEN
        REVOKE EXECUTE ON FUNCTION public.change_automation_control(UUID, UUID, TEXT, BOOLEAN, BOOLEAN, TEXT) FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE EXECUTE ON FUNCTION public.change_automation_control(UUID, UUID, TEXT, BOOLEAN, BOOLEAN, TEXT) FROM authenticated;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role') THEN
        GRANT EXECUTE ON FUNCTION public.change_automation_control(UUID, UUID, TEXT, BOOLEAN, BOOLEAN, TEXT) TO service_role;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'secretary_runtime') THEN
        GRANT EXECUTE ON FUNCTION public.change_automation_control(UUID, UUID, TEXT, BOOLEAN, BOOLEAN, TEXT) TO secretary_runtime;
    END IF;
END
$exec$;
