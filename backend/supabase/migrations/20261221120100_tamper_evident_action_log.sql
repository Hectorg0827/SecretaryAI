-- Tamper-evident action_log: per-company SHA-256 hash chain.
--
-- * Every new row gets chain_seq (1, 2, 3, ... per company), prev_hash (the
--   previous row's row_hash, or 64 zeros for the first row) and row_hash =
--   sha256(prev_hash || canonical JSON of the row). The values are computed
--   by a BEFORE INSERT trigger, so callers cannot choose them.
-- * Rows can never be updated. A row can only be deleted by the ON DELETE
--   CASCADE of its company being erased; a direct DELETE is refused even for
--   the table owner.
-- * UPDATE, DELETE and TRUNCATE are revoked from client and runtime roles.
-- * public.verify_action_log_chain(company_id) recomputes every hash and
--   reports the first broken link. It runs with the caller's rights, so RLS
--   limits an authenticated user to their own company.
--
-- It also widens the status/autonomy CHECK lists for values the application
-- already writes ('pending') or now writes (kill switch, watchdog verdicts
-- and Approve/Edit/Ignore decisions), and adds a "reason" column so every
-- decision records who, what, when and why.

ALTER TABLE public.action_log
    ADD COLUMN IF NOT EXISTS reason    TEXT,
    ADD COLUMN IF NOT EXISTS chain_seq BIGINT,
    ADD COLUMN IF NOT EXISTS prev_hash TEXT,
    ADD COLUMN IF NOT EXISTS row_hash  TEXT;

ALTER TABLE public.action_log DROP CONSTRAINT IF EXISTS action_log_status_check;
ALTER TABLE public.action_log ADD CONSTRAINT action_log_status_check CHECK (
    status IN ('executed', 'pending', 'pending_approval', 'approved', 'rejected',
               'blocked', 'edited', 'ignored', 'failed')
);
ALTER TABLE public.action_log DROP CONSTRAINT IF EXISTS action_log_autonomy_level_check;
ALTER TABLE public.action_log ADD CONSTRAINT action_log_autonomy_level_check CHECK (
    autonomy_level IN ('autonomous', 'notify', 'draft_and_wait', 'prohibited', 'control')
);
ALTER TABLE public.action_log DROP CONSTRAINT IF EXISTS action_log_reason_length;
ALTER TABLE public.action_log ADD CONSTRAINT action_log_reason_length CHECK (
    reason IS NULL OR char_length(reason) <= 2000
);

-- Canonical JSON for one row. jsonb output is deterministic (keys sorted,
-- fixed spacing), so the same row always yields the same text.
CREATE OR REPLACE FUNCTION public.action_log_canonical(
    p_id UUID, p_company_id UUID, p_chain_seq BIGINT, p_actor TEXT,
    p_action_type TEXT, p_autonomy_level TEXT, p_description TEXT,
    p_data_involved JSONB, p_status TEXT, p_approved_by UUID, p_reason TEXT,
    p_created_at TIMESTAMPTZ
) RETURNS TEXT
LANGUAGE sql IMMUTABLE
SET search_path = pg_catalog, public, pg_temp
AS $fn$
    SELECT pg_catalog.jsonb_build_object(
        'id', p_id,
        'company_id', p_company_id,
        'chain_seq', p_chain_seq,
        'actor', p_actor,
        'action_type', p_action_type,
        'autonomy_level', p_autonomy_level,
        'description', p_description,
        'data_involved', p_data_involved,
        'status', p_status,
        'approved_by', p_approved_by,
        'reason', p_reason,
        'created_at', pg_catalog.to_char(p_created_at AT TIME ZONE 'UTC',
                                         'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')
    )::text
$fn$;

CREATE OR REPLACE FUNCTION public.action_log_row_hash(p_prev_hash TEXT, p_canonical TEXT)
RETURNS TEXT
LANGUAGE sql IMMUTABLE
SET search_path = pg_catalog, public, pg_temp
AS $fn$
    SELECT pg_catalog.encode(
        pg_catalog.sha256(pg_catalog.convert_to(p_prev_hash || '|' || p_canonical, 'UTF8')),
        'hex')
$fn$;

-- Backfill existing rows into a chain (ordered by time, then id) before the
-- immutability trigger exists.
DO $backfill$
DECLARE
    r RECORD;
    v_prev TEXT;
    v_company UUID := NULL;
    v_seq BIGINT := 0;
BEGIN
    FOR r IN
        SELECT * FROM public.action_log
         WHERE row_hash IS NULL
         ORDER BY company_id, created_at NULLS FIRST, id
    LOOP
        IF v_company IS DISTINCT FROM r.company_id THEN
            v_company := r.company_id;
            SELECT chain_seq, row_hash INTO v_seq, v_prev
              FROM public.action_log
             WHERE company_id = r.company_id AND row_hash IS NOT NULL
             ORDER BY chain_seq DESC LIMIT 1;
            v_seq := coalesce(v_seq, 0);
            v_prev := coalesce(v_prev, repeat('0', 64));
        END IF;
        v_seq := v_seq + 1;
        UPDATE public.action_log
           SET created_at = coalesce(created_at, now()),
               chain_seq = v_seq,
               prev_hash = v_prev,
               row_hash = public.action_log_row_hash(
                   v_prev,
                   public.action_log_canonical(
                       r.id, r.company_id, v_seq, r.actor, r.action_type,
                       r.autonomy_level, r.description, r.data_involved,
                       r.status, r.approved_by, r.reason,
                       coalesce(r.created_at, now())))
         WHERE id = r.id
        RETURNING row_hash INTO v_prev;
    END LOOP;
END
$backfill$;

ALTER TABLE public.action_log ALTER COLUMN created_at SET NOT NULL;
ALTER TABLE public.action_log ALTER COLUMN chain_seq SET NOT NULL;
ALTER TABLE public.action_log ALTER COLUMN prev_hash SET NOT NULL;
ALTER TABLE public.action_log ALTER COLUMN row_hash SET NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS action_log_company_chain_seq
    ON public.action_log (company_id, chain_seq);

-- The chain trigger runs as the table owner so it can always read the
-- latest link and take the per-company lock; it only ever touches the row
-- being inserted.
CREATE OR REPLACE FUNCTION public.action_log_chain_insert()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $fn$
DECLARE
    v_prev TEXT;
    v_seq BIGINT;
BEGIN
    -- Serialize writers per company so the chain never forks.
    PERFORM pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtextextended('action_log:' || NEW.company_id::text, 0));
    SELECT a.chain_seq, a.row_hash INTO v_seq, v_prev
      FROM public.action_log a
     WHERE a.company_id = NEW.company_id
     ORDER BY a.chain_seq DESC
     LIMIT 1;
    NEW.id := coalesce(NEW.id, gen_random_uuid());
    NEW.created_at := coalesce(NEW.created_at, now());
    NEW.chain_seq := coalesce(v_seq, 0) + 1;
    NEW.prev_hash := coalesce(v_prev, repeat('0', 64));
    NEW.row_hash := public.action_log_row_hash(
        NEW.prev_hash,
        public.action_log_canonical(
            NEW.id, NEW.company_id, NEW.chain_seq, NEW.actor, NEW.action_type,
            NEW.autonomy_level, NEW.description, NEW.data_involved, NEW.status,
            NEW.approved_by, NEW.reason, NEW.created_at));
    RETURN NEW;
END
$fn$;

CREATE OR REPLACE FUNCTION public.action_log_reject_rewrite()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $fn$
BEGIN
    IF TG_OP = 'DELETE' THEN
        -- Allowed only as part of erasing the whole company (FK cascade runs
        -- after the parent row is gone).
        IF NOT EXISTS (SELECT 1 FROM public.companies c WHERE c.id = OLD.company_id) THEN
            RETURN OLD;
        END IF;
        RAISE EXCEPTION 'action_log is append-only: rows cannot be deleted'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RAISE EXCEPTION 'action_log is append-only: rows cannot be changed'
        USING ERRCODE = 'insufficient_privilege';
END
$fn$;

DROP TRIGGER IF EXISTS action_log_chain_insert ON public.action_log;
CREATE TRIGGER action_log_chain_insert
    BEFORE INSERT ON public.action_log
    FOR EACH ROW EXECUTE FUNCTION public.action_log_chain_insert();

DROP TRIGGER IF EXISTS action_log_reject_rewrite ON public.action_log;
CREATE TRIGGER action_log_reject_rewrite
    BEFORE UPDATE OR DELETE ON public.action_log
    FOR EACH ROW EXECUTE FUNCTION public.action_log_reject_rewrite();

REVOKE EXECUTE ON FUNCTION public.action_log_chain_insert() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.action_log_reject_rewrite() FROM PUBLIC;

-- Least privilege: runtime and client roles may read and append only.
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE public.action_log FROM PUBLIC;
DO $grants$
DECLARE
    v_role TEXT;
BEGIN
    FOREACH v_role IN ARRAY ARRAY['anon', 'authenticated', 'service_role',
                                   'secretary_runtime', 'secretary_executor',
                                   'secretary_registrar']
    LOOP
        IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = v_role) THEN
            EXECUTE pg_catalog.format(
                'REVOKE UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON TABLE public.action_log FROM %I',
                v_role);
        END IF;
    END LOOP;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON TABLE public.action_log FROM anon;
    END IF;
END
$grants$;

-- Recompute and check the whole chain of one company.
CREATE OR REPLACE FUNCTION public.verify_action_log_chain(p_company_id UUID)
RETURNS TABLE (ok BOOLEAN, rows_checked BIGINT, first_broken_seq BIGINT, problem TEXT)
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, public, pg_temp
AS $fn$
DECLARE
    r RECORD;
    v_expected_prev TEXT := repeat('0', 64);
    v_expected_seq BIGINT := 1;
    v_count BIGINT := 0;
BEGIN
    FOR r IN
        SELECT * FROM public.action_log a
         WHERE a.company_id = p_company_id
         ORDER BY a.chain_seq
    LOOP
        v_count := v_count + 1;
        IF r.chain_seq <> v_expected_seq THEN
            RETURN QUERY SELECT false, v_count, r.chain_seq, 'missing row before this sequence number'::text;
            RETURN;
        END IF;
        IF r.prev_hash <> v_expected_prev THEN
            RETURN QUERY SELECT false, v_count, r.chain_seq, 'previous-hash link does not match'::text;
            RETURN;
        END IF;
        IF r.row_hash <> public.action_log_row_hash(
               r.prev_hash,
               public.action_log_canonical(
                   r.id, r.company_id, r.chain_seq, r.actor, r.action_type,
                   r.autonomy_level, r.description, r.data_involved, r.status,
                   r.approved_by, r.reason, r.created_at)) THEN
            RETURN QUERY SELECT false, v_count, r.chain_seq, 'row content does not match its hash'::text;
            RETURN;
        END IF;
        v_expected_prev := r.row_hash;
        v_expected_seq := v_expected_seq + 1;
    END LOOP;
    RETURN QUERY SELECT true, v_count, NULL::bigint, NULL::text;
END
$fn$;

REVOKE EXECUTE ON FUNCTION public.verify_action_log_chain(UUID) FROM PUBLIC;
DO $exec$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'anon') THEN
        REVOKE EXECUTE ON FUNCTION public.verify_action_log_chain(UUID) FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'authenticated') THEN
        GRANT EXECUTE ON FUNCTION public.verify_action_log_chain(UUID) TO authenticated;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role') THEN
        GRANT EXECUTE ON FUNCTION public.verify_action_log_chain(UUID) TO service_role;
    END IF;
END
$exec$;
