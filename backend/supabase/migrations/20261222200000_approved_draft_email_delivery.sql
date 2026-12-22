-- Lion BI: deliver approved drafts by email through the durable execution ledger.
--
-- Approved customer replies (email_reply), supplier purchase orders
-- (purchase_order) and payment reminders (draft_collection_reminder) are
-- frozen into the immutable agent_execution_email_payloads snapshot at
-- approval time and then sent once by the scheduled worker
-- (backend/tasks/approved_email_delivery.py).
--
-- Additive only. Requires the V10-V15 execution ledger migrations
-- (20261024015157 .. 20261024025115). Every function lives in the private
-- secretary_internal schema and is executable only by the dedicated
-- secretary_executor role, never by anon, authenticated or service_role.
-- DO NOT APPLY to staging or production without an environment-scoped
-- approval (GEMINI.md section 2).

-- ── 1. Per-send delivery tracking (one row per approved execution) ─────────
CREATE TABLE IF NOT EXISTS public.agent_execution_deliveries (
    company_id                    UUID NOT NULL,
    execution_id                  UUID NOT NULL,
    draft_id                      UUID NOT NULL,
    action_type                   TEXT NOT NULL CHECK (action_type IN
                                      ('email_reply', 'purchase_order', 'draft_collection_reminder')),
    approved_by                   UUID,
    financial_disclosure_approved BOOLEAN NOT NULL DEFAULT FALSE,
    max_attempts                  INTEGER NOT NULL DEFAULT 5 CHECK (max_attempts BETWEEN 1 AND 10),
    next_attempt_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_error_code               TEXT CHECK (last_error_code IS NULL OR char_length(last_error_code) <= 64),
    last_error_reason             TEXT CHECK (last_error_reason IS NULL OR char_length(last_error_reason) <= 300),
    provider                      TEXT CHECK (provider IS NULL OR provider IN ('gmail', 'outlook', 'simulated')),
    provider_message_id           TEXT CHECK (provider_message_id IS NULL OR char_length(provider_message_id) <= 300),
    sent_at                       TIMESTAMPTZ,
    created_at                    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, execution_id),
    FOREIGN KEY (company_id, execution_id) REFERENCES public.agent_executions(company_id, id),
    FOREIGN KEY (company_id, draft_id) REFERENCES public.drafts(company_id, id)
);
CREATE INDEX IF NOT EXISTS idx_agent_execution_deliveries_draft
    ON public.agent_execution_deliveries(company_id, draft_id);
CREATE INDEX IF NOT EXISTS idx_agent_execution_deliveries_due
    ON public.agent_execution_deliveries(next_attempt_at);

ALTER TABLE public.agent_execution_deliveries ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agent_execution_deliveries_tenant_read ON public.agent_execution_deliveries;
CREATE POLICY agent_execution_deliveries_tenant_read ON public.agent_execution_deliveries
    FOR SELECT TO authenticated
    USING (company_id = ((auth.jwt() ->> 'company_id'))::uuid);

-- Read-only for API callers; every write goes through the private functions
-- below. No INSERT/UPDATE/DELETE/TRUNCATE for any client or service role.
REVOKE ALL ON TABLE public.agent_execution_deliveries
    FROM PUBLIC, anon, authenticated, service_role, secretary_executor;
GRANT SELECT ON TABLE public.agent_execution_deliveries TO authenticated, service_role;

-- ── 2. Allow a reviewed retry transition: running -> queued ────────────────
-- Identical to the V10 guard plus exactly one new transition, used only by
-- secretary_internal.retry_outbound_email_later after the provider explicitly
-- refused the message (nothing was sent). The claim must be cleared.
CREATE OR REPLACE FUNCTION public.guard_agent_execution_transition() RETURNS TRIGGER
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $guard$
DECLARE
    v_draft_status TEXT;
    v_action_type TEXT;
BEGIN
    IF TG_OP='INSERT' THEN
        SELECT status,action_type INTO v_draft_status,v_action_type FROM drafts
          WHERE company_id=NEW.company_id AND id=NEW.draft_id;
        IF v_draft_status NOT IN ('approved','edited_and_approved')
           OR NEW.state <> 'queued' OR NEW.attempt <> 0
           OR v_action_type IS DISTINCT FROM NEW.action_type
           OR NEW.external_reference IS NOT NULL THEN
            RAISE EXCEPTION 'execution must start queued for an approved draft'
              USING ERRCODE='23514';
        END IF;
    ELSIF TG_OP='UPDATE' THEN
        IF NEW.id<>OLD.id OR NEW.company_id<>OLD.company_id
           OR NEW.draft_id<>OLD.draft_id
           OR NEW.idempotency_key<>OLD.idempotency_key
           OR NEW.action_type<>OLD.action_type OR NEW.created_at<>OLD.created_at THEN
            RAISE EXCEPTION 'execution identity is immutable' USING ERRCODE='23514';
        END IF;
        IF NEW.state=OLD.state THEN
            RAISE EXCEPTION 'execution updates require state transition'
              USING ERRCODE='23514';
        END IF;
        IF NOT (
            (OLD.state='queued' AND NEW.state IN ('running','failed')) OR
            (OLD.state='running' AND NEW.state IN
                ('completed','failed','needs_reconciliation','queued')) OR
            (OLD.state='failed' AND NEW.state='queued') OR
            (OLD.state='needs_reconciliation' AND NEW.state IN ('completed','failed'))
        ) THEN
            RAISE EXCEPTION 'invalid execution state transition' USING ERRCODE='23514';
        END IF;
        IF (OLD.state='queued' AND NEW.state='running'
            AND NEW.attempt<>OLD.attempt+1) OR
           (NOT (OLD.state='queued' AND NEW.state='running')
            AND NEW.attempt<>OLD.attempt) THEN
            RAISE EXCEPTION 'invalid attempt counter' USING ERRCODE='23514';
        END IF;
        IF OLD.state='running' AND NEW.state='queued'
           AND (NEW.claim_token IS NOT NULL OR NEW.external_reference IS NOT NULL) THEN
            RAISE EXCEPTION 'a retried execution must release its claim'
              USING ERRCODE='23514';
        END IF;
        -- Requeuing or reconciling uncertain effects requires future explicit
        -- privileged RPCs; never authorize these by generic table writes.
        IF OLD.state IN ('failed','needs_reconciliation') THEN
            RAISE EXCEPTION 'requeue and reconciliation require reviewed RPC'
              USING ERRCODE='42501';
        END IF;
        NEW.updated_at:=now();
    ELSE
        RAISE EXCEPTION 'execution history cannot be deleted'
          USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END
$guard$;

-- ── 3. Approve + freeze the exact email + queue, in one transaction ────────
CREATE OR REPLACE FUNCTION secretary_internal.approve_and_queue_outbound_email(
  p_company_id UUID, p_draft_id UUID, p_actor UUID,
  p_expected_content JSONB, p_idempotency_key TEXT,
  p_edited_content JSONB DEFAULT NULL,
  p_financial_disclosure_approved BOOLEAN DEFAULT FALSE
) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $approve$
DECLARE
  d drafts%ROWTYPE; v_execution_id UUID; next_status TEXT;
  payload JSONB; v_recipient TEXT; v_subject TEXT; v_body TEXT;
BEGIN
  IF p_company_id IS NULL OR p_draft_id IS NULL OR p_actor IS NULL OR
     p_expected_content IS NULL OR jsonb_typeof(p_expected_content)<>'object'
     OR p_idempotency_key IS NULL OR
     length(p_idempotency_key) NOT BETWEEN 1 AND 200 OR
     (p_edited_content IS NOT NULL AND jsonb_typeof(p_edited_content)<>'object') THEN
    RAISE EXCEPTION 'invalid approval request' USING ERRCODE='22023';
  END IF;
  IF NOT EXISTS(
    SELECT 1 FROM users WHERE id=p_actor AND company_id=p_company_id
      AND is_active AND role IN ('owner','manager')
  ) THEN
    RAISE EXCEPTION 'approval actor is not authorized' USING ERRCODE='42501';
  END IF;
  SELECT * INTO d FROM drafts WHERE company_id=p_company_id
    AND id=p_draft_id FOR UPDATE;
  IF NOT FOUND OR d.action_type NOT IN
     ('email_reply','purchase_order','draft_collection_reminder') THEN
    RAISE EXCEPTION 'eligible email draft not found' USING ERRCODE='P0002';
  END IF;
  IF d.content IS DISTINCT FROM p_expected_content THEN
    RAISE EXCEPTION 'draft changed since policy evaluation' USING ERRCODE='40001';
  END IF;
  IF d.status IN ('approved','edited_and_approved') THEN
    SELECT id INTO v_execution_id FROM agent_executions
     WHERE company_id=p_company_id AND draft_id=p_draft_id
       AND idempotency_key=p_idempotency_key;
    IF NOT FOUND OR NOT EXISTS(
      SELECT 1 FROM agent_execution_email_payloads e
      WHERE e.company_id=p_company_id AND e.execution_id=v_execution_id
    ) THEN
      RAISE EXCEPTION 'approved draft lacks matching immutable payload'
        USING ERRCODE='23505';
    END IF;
    RETURN jsonb_build_object('queued',FALSE,'already_processed',TRUE,
                              'execution_id',v_execution_id,'status',d.status);
  END IF;
  IF d.status<>'pending' THEN
    RAISE EXCEPTION 'draft is not pending' USING ERRCODE='42501';
  END IF;
  payload:=coalesce(p_edited_content,d.content);
  v_recipient:=btrim(coalesce(nullif(btrim(payload->>'to'),''),payload->>'to_email'));
  v_subject:=coalesce(payload->>'subject','');
  v_body:=payload->>'body';
  -- Exactly one well-formed address: no lists, display names or headers.
  IF v_recipient IS NULL OR length(v_recipient) NOT BETWEEN 3 AND 320
     OR v_recipient !~ '^[^@,;<>[:space:]]+@[^@,;<>[:space:]]+[.][^@,;<>[:space:]]+$'
     OR v_body IS NULL OR length(v_body) NOT BETWEEN 1 AND 200000
     OR length(v_subject)>998 OR v_subject ~ '[\r\n]' THEN
    RAISE EXCEPTION 'invalid approved email recipient or body'
      USING ERRCODE='22023';
  END IF;
  next_status:=CASE WHEN p_edited_content IS NULL
    THEN 'approved' ELSE 'edited_and_approved' END;
  UPDATE drafts SET status=next_status,reviewed_by=p_actor,reviewed_at=now(),
    content=payload WHERE company_id=p_company_id AND id=p_draft_id;
  INSERT INTO agent_executions(company_id,draft_id,idempotency_key,action_type)
    VALUES(p_company_id,p_draft_id,p_idempotency_key,d.action_type)
    RETURNING id INTO v_execution_id;
  INSERT INTO agent_execution_email_payloads(
    company_id,execution_id,recipient,subject,body,payload_sha256
  ) VALUES(
    p_company_id,v_execution_id,v_recipient,v_subject,v_body,
    encode(digest(convert_to(payload::TEXT,'UTF8'),'sha256'),'hex')
  );
  INSERT INTO agent_execution_deliveries(
    company_id,execution_id,draft_id,action_type,approved_by,
    financial_disclosure_approved
  ) VALUES(
    p_company_id,v_execution_id,p_draft_id,d.action_type,p_actor,
    coalesce(p_financial_disclosure_approved,FALSE)
  );
  RETURN jsonb_build_object('queued',TRUE,'already_processed',FALSE,
                            'execution_id',v_execution_id,'status',next_status);
END
$approve$;

-- ── 4. Worker: list queued sends that are due (all companies) ──────────────
-- Returns identities only; the email itself is read by the atomic claim.
-- Companies whose automation is paused (automation_controls, migration
-- 20261221120000) are left out, so their waiting emails can never fill the
-- batch and starve other companies; they are listed again once resumed.
CREATE OR REPLACE FUNCTION secretary_internal.list_due_outbound_emails(
  p_limit INTEGER
) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $due$
DECLARE v_items JSONB;
BEGIN
  SELECT coalesce(jsonb_agg(jsonb_build_object(
           'company_id',q.company_id,'execution_id',q.id)), '[]'::jsonb)
    INTO v_items
    FROM (
      SELECT e.company_id, e.id
        FROM agent_executions e
        JOIN agent_execution_email_payloads p
          ON p.company_id=e.company_id AND p.execution_id=e.id
        LEFT JOIN agent_execution_deliveries dl
          ON dl.company_id=e.company_id AND dl.execution_id=e.id
       WHERE e.state='queued'
         AND coalesce(dl.next_attempt_at,e.created_at)<=now()
         AND NOT EXISTS (
           SELECT 1 FROM automation_controls ac
            WHERE ac.company_id=e.company_id AND ac.paused
         )
       ORDER BY coalesce(dl.next_attempt_at,e.created_at), e.id
       LIMIT least(greatest(coalesce(p_limit,25),1),200)
    ) q;
  RETURN jsonb_build_object('items',v_items);
END
$due$;

-- ── 5. Worker: atomically claim the frozen email + delivery facts ──────────
-- Production passes p_staging_recipient NULL. Staging passes its single
-- allowlisted mailbox, and the V15 staging claim refuses anything else
-- BEFORE the execution leaves 'queued'.
CREATE OR REPLACE FUNCTION secretary_internal.claim_outbound_email(
  p_company_id UUID, p_execution_id UUID, p_worker_id TEXT,
  p_staging_recipient TEXT DEFAULT NULL
) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $claim$
DECLARE result JSONB; e agent_executions%ROWTYPE; dl agent_execution_deliveries%ROWTYPE;
BEGIN
  IF p_staging_recipient IS NULL THEN
    result:=secretary_internal.claim_approved_email(
      p_company_id,p_execution_id,p_worker_id);
  ELSE
    result:=secretary_internal.claim_staging_email(
      p_company_id,p_execution_id,p_worker_id,p_staging_recipient);
  END IF;
  IF result->>'claimed'<>'true' THEN RETURN result; END IF;
  SELECT * INTO e FROM agent_executions
    WHERE company_id=p_company_id AND id=p_execution_id;
  SELECT * INTO dl FROM agent_execution_deliveries
    WHERE company_id=p_company_id AND execution_id=p_execution_id;
  RETURN result || jsonb_build_object(
    'draft_id',e.draft_id,
    'action_type',e.action_type,
    'approved_by',dl.approved_by,
    'financial_disclosure_approved',coalesce(dl.financial_disclosure_approved,FALSE),
    'max_attempts',coalesce(dl.max_attempts,5)
  );
END
$claim$;

-- Shared upsert of the delivery record (used by the two functions below).
CREATE OR REPLACE FUNCTION secretary_internal.record_outbound_delivery(
  p_company_id UUID, p_execution_id UUID, p_error_code TEXT, p_reason TEXT,
  p_provider TEXT, p_provider_message_id TEXT, p_sent BOOLEAN,
  p_next_attempt_at TIMESTAMPTZ
) RETURNS VOID LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $record$
DECLARE e agent_executions%ROWTYPE;
BEGIN
  SELECT * INTO e FROM agent_executions
    WHERE company_id=p_company_id AND id=p_execution_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'execution not found' USING ERRCODE='P0002';
  END IF;
  INSERT INTO agent_execution_deliveries AS dl(
    company_id,execution_id,draft_id,action_type,last_error_code,
    last_error_reason,provider,provider_message_id,sent_at,next_attempt_at
  ) VALUES(
    p_company_id,p_execution_id,e.draft_id,e.action_type,
    left(p_error_code,64),left(p_reason,300),p_provider,
    left(p_provider_message_id,300),
    CASE WHEN p_sent THEN now() END,coalesce(p_next_attempt_at,now())
  )
  ON CONFLICT (company_id,execution_id) DO UPDATE SET
    last_error_code=EXCLUDED.last_error_code,
    last_error_reason=EXCLUDED.last_error_reason,
    provider=coalesce(EXCLUDED.provider,dl.provider),
    provider_message_id=coalesce(EXCLUDED.provider_message_id,dl.provider_message_id),
    sent_at=coalesce(EXCLUDED.sent_at,dl.sent_at),
    next_attempt_at=coalesce(p_next_attempt_at,dl.next_attempt_at),
    updated_at=now();
END
$record$;

-- ── 6. Worker: finalize a claimed send (completed / failed / uncertain) ────
CREATE OR REPLACE FUNCTION secretary_internal.finish_outbound_email(
  p_company_id UUID, p_execution_id UUID, p_claim_token UUID,
  p_outcome TEXT, p_error_code TEXT DEFAULT NULL, p_reason TEXT DEFAULT NULL,
  p_provider TEXT DEFAULT NULL, p_provider_message_id TEXT DEFAULT NULL
) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $finish$
DECLARE result JSONB;
BEGIN
  result:=secretary_internal.finish_agent_execution(
    p_company_id,p_execution_id,p_claim_token,p_outcome,
    left(p_provider_message_id,300),left(p_error_code,64));
  IF result->>'finalized'='true' THEN
    PERFORM secretary_internal.record_outbound_delivery(
      p_company_id,p_execution_id,p_error_code,p_reason,p_provider,
      p_provider_message_id,p_outcome='completed',NULL);
  END IF;
  RETURN result;
END
$finish$;

-- ── 7. Worker: provider refused (nothing sent) -> retry later, bounded ─────
CREATE OR REPLACE FUNCTION secretary_internal.retry_outbound_email_later(
  p_company_id UUID, p_execution_id UUID, p_claim_token UUID,
  p_error_code TEXT, p_reason TEXT, p_delay_seconds INTEGER
) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $retry$
DECLARE e agent_executions%ROWTYPE; v_max INTEGER; v_delay INTEGER;
BEGIN
  IF p_company_id IS NULL OR p_execution_id IS NULL OR p_claim_token IS NULL THEN
    RAISE EXCEPTION 'invalid retry request' USING ERRCODE='22023';
  END IF;
  SELECT * INTO e FROM agent_executions
    WHERE company_id=p_company_id AND id=p_execution_id
      AND state='running' AND claim_token=p_claim_token
    FOR UPDATE;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('requeued',FALSE,'finalized',FALSE);
  END IF;
  SELECT max_attempts INTO v_max FROM agent_execution_deliveries
    WHERE company_id=p_company_id AND execution_id=p_execution_id;
  v_max:=coalesce(v_max,5);
  IF e.attempt>=v_max THEN
    RETURN secretary_internal.finish_outbound_email(
      p_company_id,p_execution_id,p_claim_token,'failed',
      p_error_code,p_reason,NULL,NULL)
      || jsonb_build_object('requeued',FALSE);
  END IF;
  v_delay:=least(greatest(coalesce(p_delay_seconds,300),60),86400);
  UPDATE agent_executions SET state='queued',claim_token=NULL,claimed_at=NULL,
    worker_id=NULL,last_error_code=left(p_error_code,64)
  WHERE company_id=p_company_id AND id=p_execution_id;
  PERFORM secretary_internal.record_outbound_delivery(
    p_company_id,p_execution_id,p_error_code,p_reason,NULL,NULL,FALSE,
    now()+make_interval(secs=>v_delay));
  RETURN jsonb_build_object('requeued',TRUE,'finalized',FALSE,
                            'attempt',e.attempt,'max_attempts',v_max);
END
$retry$;

-- ── 8. Privileges: only the dedicated executor role ────────────────────────
REVOKE ALL ON FUNCTION
  secretary_internal.approve_and_queue_outbound_email(UUID,UUID,UUID,JSONB,TEXT,JSONB,BOOLEAN),
  secretary_internal.list_due_outbound_emails(INTEGER),
  secretary_internal.claim_outbound_email(UUID,UUID,TEXT,TEXT),
  secretary_internal.record_outbound_delivery(UUID,UUID,TEXT,TEXT,TEXT,TEXT,BOOLEAN,TIMESTAMPTZ),
  secretary_internal.finish_outbound_email(UUID,UUID,UUID,TEXT,TEXT,TEXT,TEXT,TEXT),
  secretary_internal.retry_outbound_email_later(UUID,UUID,UUID,TEXT,TEXT,INTEGER)
  FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION
  secretary_internal.approve_and_queue_outbound_email(UUID,UUID,UUID,JSONB,TEXT,JSONB,BOOLEAN),
  secretary_internal.list_due_outbound_emails(INTEGER),
  secretary_internal.claim_outbound_email(UUID,UUID,TEXT,TEXT),
  secretary_internal.finish_outbound_email(UUID,UUID,UUID,TEXT,TEXT,TEXT,TEXT,TEXT),
  secretary_internal.retry_outbound_email_later(UUID,UUID,UUID,TEXT,TEXT,INTEGER)
  TO secretary_executor;
