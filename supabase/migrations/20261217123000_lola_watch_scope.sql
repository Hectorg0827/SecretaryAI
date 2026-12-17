-- Private pilot. This migration enables no project or user by itself.
-- The database operator pins one synthetic company on the designated pilot only.
BEGIN;
REVOKE ALL PRIVILEGES ON TABLE public.lola_watches FROM PUBLIC, anon, authenticated, service_role;
REVOKE UPDATE (revision, plan, data, paused, due_at) ON public.lola_watches FROM service_role;
CREATE SCHEMA lola_pilot;
REVOKE ALL ON SCHEMA lola_pilot FROM PUBLIC, anon, authenticated, service_role;
CREATE TABLE lola_pilot.scope (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    project_ref text NOT NULL CHECK (project_ref ~ '^[a-z0-9]{20}$' AND project_ref NOT IN
        ('fbozcejrrfgnufstadli','xerktvdgjvjozvckjyfp','gpeytsazslopipmplixe',
         'toujmmvlgktprabjbccq','djfcginvavwuyfxxlyjv','keopiqwmcrftydjvztev','ontqkqgofkghsdgtqwsm')),
    company_id uuid NOT NULL UNIQUE REFERENCES public.companies(id) ON DELETE CASCADE
);
REVOKE ALL ON lola_pilot.scope FROM PUBLIC, anon, authenticated, service_role;

-- PostgREST service_role bypasses RLS, so it receives EXECUTE only. The
-- database verifies the single-company scope separately from FastAPI.
-- No dynamic SQL, no user-selectable columns, no raw table access.
CREATE FUNCTION public.lola_watch_access(
    p_project text, p_company uuid, p_actor uuid, p_op text,
    p_id uuid, p_revision integer, p_values jsonb
) RETURNS SETOF jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM lola_pilot.scope s
                   WHERE s.company_id = p_company AND s.project_ref = p_project) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Private watch scope not approved';
    END IF;

    IF p_op = 'due' AND p_actor IS NULL THEN
        RETURN QUERY SELECT jsonb_build_object('company_id', w.company_id, 'user_id', w.user_id,
                                               'id', w.id, 'revision', w.revision)
            FROM public.lola_watches w
            WHERE w.company_id = p_company AND NOT w.paused
              AND w.due_at <= (p_values->>'before')::timestamptz
            ORDER BY w.due_at, w.id LIMIT 40;
        RETURN;
    END IF;
    IF p_op = 'retry' THEN
        UPDATE public.lola_watches w
           SET due_at = (p_values->>'due_at')::timestamptz, revision = w.revision + 1
         WHERE w.company_id = p_company AND w.user_id = p_actor AND w.id = p_id
           AND w.revision = p_revision AND NOT w.paused;
        RETURN;
    END IF;

    PERFORM 1 FROM public.users u WHERE u.company_id = p_company AND u.id = p_actor
        AND u.is_active IS TRUE AND u.role IN ('owner', 'manager') FOR SHARE;
    IF NOT FOUND THEN
        RAISE insufficient_privilege USING MESSAGE = 'Active watch owner required';
    END IF;

    IF p_op = 'list' OR (p_op = 'get' AND p_id IS NOT NULL) THEN
        RETURN QUERY SELECT to_jsonb(w) FROM public.lola_watches w
         WHERE w.company_id = p_company AND w.user_id = p_actor AND (p_op = 'list' OR w.id = p_id)
         ORDER BY w.created_at, w.id LIMIT 12;
    ELSIF p_op = 'create' THEN
        RETURN QUERY INSERT INTO public.lola_watches AS w
            (id, company_id, user_id, slot, plan, data, due_at)
          VALUES (p_id, p_company, p_actor, (p_values->>'slot')::smallint, p_values->'plan',
                  p_values->'data', (p_values->>'due_at')::timestamptz)
          RETURNING to_jsonb(w);
    ELSIF p_op = 'save' THEN
        RETURN QUERY UPDATE public.lola_watches w SET
            revision = w.revision + 1, plan = p_values->'plan', data = p_values->'data',
            paused = (p_values->>'paused')::boolean, due_at = (p_values->>'due_at')::timestamptz
         WHERE w.company_id = p_company AND w.user_id = p_actor AND w.id = p_id AND w.revision = p_revision
         RETURNING to_jsonb(w);
    ELSIF p_op = 'remove' THEN
        RETURN QUERY DELETE FROM public.lola_watches w
         WHERE w.company_id = p_company AND w.user_id = p_actor AND w.id = p_id AND w.revision = p_revision
         RETURNING jsonb_build_object('id', w.id);
    ELSE
        RAISE invalid_parameter_value USING MESSAGE = 'Invalid watch operation';
    END IF;
END;
$$;
REVOKE ALL ON FUNCTION public.lola_watch_access(text,uuid,uuid,text,uuid,integer,jsonb)
    FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.lola_watch_access(text,uuid,uuid,text,uuid,integer,jsonb) TO service_role;
COMMIT;
