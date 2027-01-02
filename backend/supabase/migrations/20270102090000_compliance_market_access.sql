-- Market access uses the existing filing packets and append-only audit history.
-- Application changes and their history must commit or roll back together.
CREATE OR REPLACE FUNCTION public.compliance_market_access_audit()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    p jsonb := NEW.payload->'market_access';
    actor uuid;
    prior text;
    audit_event text;
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.payload ? 'market_access'
       AND NOT (NEW.payload ? 'market_access') THEN
        RAISE EXCEPTION 'Market access record cannot be converted';
    END IF;
    IF p IS NULL THEN
        RETURN NEW;
    END IF;
    actor := (p->>'last_actor')::uuid;
    IF actor IS NULL OR NOT EXISTS (
        SELECT 1 FROM public.users u WHERE u.id = actor
        AND u.company_id = NEW.company_id AND u.is_active IS TRUE
    ) THEN
        RAISE EXCEPTION 'Market access actor must belong to company';
    END IF;
    IF NEW.packet_type <> 'permit_application_prep'
       OR NEW.jurisdiction_code <> 'US-' || (p->>'destination_state') THEN
        RAISE EXCEPTION 'Invalid market access scope';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'draft' OR actor <> NEW.created_by THEN
            RAISE EXCEPTION 'Market access must start as draft';
        END IF;
        audit_event := 'created';
    ELSE
        IF NOT (OLD.payload ? 'market_access') OR
           (OLD.payload->'market_access'->>'home_state', OLD.payload->'market_access'->>'destination_state',
            OLD.payload->'market_access'->>'program', OLD.payload->'market_access'->>'category',
            OLD.payload->'market_access'->>'activity')
            IS DISTINCT FROM
           (p->>'home_state', p->>'destination_state', p->>'program', p->>'category', p->>'activity') THEN
            RAISE EXCEPTION 'Market access scope is immutable';
        END IF;
        prior := OLD.status;
        IF NOT (CASE prior
            WHEN 'draft' THEN NEW.status IN ('ready_for_review','void')
            WHEN 'ready_for_review' THEN NEW.status IN ('draft','signed_off','void')
            WHEN 'signed_off' THEN NEW.status IN ('submitted_externally','void')
            WHEN 'submitted_externally' THEN NEW.status IN ('accepted','rejected')
            WHEN 'rejected' THEN NEW.status = 'draft'
            ELSE false END) THEN
            RAISE EXCEPTION 'Invalid market access status transition';
        END IF;
        IF NEW.status IN ('signed_off','accepted','rejected','void') AND NOT EXISTS (
            SELECT 1 FROM public.users u WHERE u.id = actor AND u.company_id = NEW.company_id
            AND u.is_active IS TRUE AND u.role IN ('owner','manager')
        ) THEN
            RAISE EXCEPTION 'Market access decision requires owner or manager';
        END IF;
        IF NEW.status IN ('ready_for_review','signed_off') AND (
            coalesce(p->>'source_url','') !~ '^https://[^[:space:]]+
            nullif(btrim(p->>'authorization_number'), '') IS NULL
            OR NEW.certificate_url IS NULL OR p->>'issued_on' IS NULL
            OR (p->>'issued_on')::date > CURRENT_DATE
            OR (p->>'expires_on' IS NULL AND coalesce(p->>'no_expiry_attested','false') <> 'true')
            OR (p->>'expires_on' IS NOT NULL AND
                ((p->>'expires_on')::date < (p->>'issued_on')::date OR p->>'no_expiry_attested' = 'true'))
        ) THEN
            RAISE EXCEPTION 'Agency evidence required';
        END IF;
        audit_event := 'status_changed';
    END IF;
    INSERT INTO public.compliance_department_events
        (company_id, subject_type, subject_id, event_type, from_status, to_status,
         actor_id, source_url, note, snapshot)
    VALUES (NEW.company_id, 'filing_packet', NEW.id, audit_event, prior, NEW.status,
        actor, coalesce(NEW.certificate_url, p->>'source_url'), coalesce(p->>'last_note',''),
        jsonb_build_object('market_access', p - 'last_actor' - 'last_note',
                           'submitted_reference', NEW.submitted_reference));
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION public.compliance_market_access_audit() FROM PUBLIC, anon, authenticated;
DROP TRIGGER IF EXISTS trg_compliance_market_access_audit ON public.compliance_filing_packets;
CREATE TRIGGER trg_compliance_market_access_audit
AFTER INSERT OR UPDATE ON public.compliance_filing_packets
FOR EACH ROW EXECUTE FUNCTION public.compliance_market_access_audit();

-- API fails closed before writes when the transactional audit migration is absent.
CREATE OR REPLACE FUNCTION public.compliance_market_access_ready()
RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$ SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger
    WHERE tgname = 'trg_compliance_market_access_audit'
    AND tgrelid = 'public.compliance_filing_packets'::regclass AND tgenabled IN ('O','A')) $$;
REVOKE ALL ON FUNCTION public.compliance_market_access_ready() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.compliance_market_access_ready() TO service_role;

            OR coalesce(length(btrim(p->>'review_note')),0) < 10
            OR coalesce(jsonb_typeof(p->'checklist'),'') <> 'array'
            OR NOT coalesce((p->'checklist') ?& ARRAY['scope','entity','documents','obligations'],false)
        ) THEN
            RAISE EXCEPTION 'Market access review evidence required';
        END IF;
        IF NEW.status = 'signed_off' AND (NEW.signed_by IS DISTINCT FROM actor
            OR coalesce(length(btrim(p->>'last_note')),0) < 10) THEN
            RAISE EXCEPTION 'Signed-off authorization review required';
        END IF;
        IF NEW.status = 'accepted' AND (
            nullif(btrim(p->>'authorization_number'), '') IS NULL
            OR NEW.certificate_url IS NULL OR p->>'issued_on' IS NULL
            OR (p->>'expires_on' IS NULL AND coalesce(p->>'no_expiry_attested','false') <> 'true')
        ) THEN
            RAISE EXCEPTION 'Agency evidence required';
        END IF;
        audit_event := 'status_changed';
    END IF;
    INSERT INTO public.compliance_department_events
        (company_id, subject_type, subject_id, event_type, from_status, to_status,
         actor_id, source_url, note, snapshot)
    VALUES (NEW.company_id, 'filing_packet', NEW.id, audit_event, prior, NEW.status,
        actor, coalesce(NEW.certificate_url, p->>'source_url'), coalesce(p->>'last_note',''),
        jsonb_build_object('market_access', p - 'last_actor' - 'last_note',
                           'submitted_reference', NEW.submitted_reference));
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION public.compliance_market_access_audit() FROM PUBLIC, anon, authenticated;
DROP TRIGGER IF EXISTS trg_compliance_market_access_audit ON public.compliance_filing_packets;
CREATE TRIGGER trg_compliance_market_access_audit
AFTER INSERT OR UPDATE ON public.compliance_filing_packets
FOR EACH ROW EXECUTE FUNCTION public.compliance_market_access_audit();

-- API fails closed before writes when the transactional audit migration is absent.
CREATE OR REPLACE FUNCTION public.compliance_market_access_ready()
RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$ SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger
    WHERE tgname = 'trg_compliance_market_access_audit'
    AND tgrelid = 'public.compliance_filing_packets'::regclass AND tgenabled IN ('O','A')) $$;
REVOKE ALL ON FUNCTION public.compliance_market_access_ready() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.compliance_market_access_ready() TO service_role;
