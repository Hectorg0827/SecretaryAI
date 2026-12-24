-- Lion BI: what each company's AI use costs, and its monthly limit.
-- Additive only. RLS on; the server is the only reader and writer.
-- No question, answer or customer text is stored.
--
-- ai_usage_events:    one row per AI call. Append-only.
-- ai_usage_monthly:   running totals per company, month (UTC), task and model.
-- ai_usage_user_monthly: running total per person, for their own meter.
-- ai_spending_limits: optional limit for one company; without a row the
--                     server's AI_MONTHLY_LIMIT_USD applies. Set by Lion BI's
--                     operator, never by the app.
-- Costs are whole micro-dollars (1,000,000 = $1), so totals are exact.

CREATE TABLE IF NOT EXISTS ai_usage_events (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id         UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    task               TEXT NOT NULL CHECK (length(btrim(task)) BETWEEN 1 AND 60),
    provider           TEXT NOT NULL CHECK (length(btrim(provider)) BETWEEN 1 AND 40),
    model              TEXT NOT NULL CHECK (length(btrim(model)) BETWEEN 1 AND 100),
    input_tokens       BIGINT NOT NULL CHECK (input_tokens >= 0),
    output_tokens      BIGINT NOT NULL CHECK (output_tokens >= 0),
    cache_write_tokens BIGINT NOT NULL CHECK (cache_write_tokens >= 0),
    cache_read_tokens  BIGINT NOT NULL CHECK (cache_read_tokens >= 0),
    cost_micro_usd     BIGINT NOT NULL CHECK (cost_micro_usd >= 0),
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_ai_usage_events_company ON ai_usage_events(company_id, created_at DESC);

CREATE TABLE IF NOT EXISTS ai_usage_monthly (
    company_id     UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    month          DATE NOT NULL CHECK (EXTRACT(DAY FROM month) = 1),
    task           TEXT NOT NULL,
    model          TEXT NOT NULL,
    calls          BIGINT NOT NULL CHECK (calls >= 0),
    cost_micro_usd BIGINT NOT NULL CHECK (cost_micro_usd >= 0),
    PRIMARY KEY (company_id, month, task, model)
);

CREATE TABLE IF NOT EXISTS ai_usage_user_monthly (
    company_id     UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    month          DATE NOT NULL CHECK (EXTRACT(DAY FROM month) = 1),
    user_id        UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    calls          BIGINT NOT NULL CHECK (calls >= 0),
    cost_micro_usd BIGINT NOT NULL CHECK (cost_micro_usd >= 0),
    PRIMARY KEY (company_id, month, user_id)
);

CREATE TABLE IF NOT EXISTS ai_spending_limits (
    company_id        UUID PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
    monthly_limit_usd NUMERIC(12,2) NOT NULL CHECK (monthly_limit_usd >= 0),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION record_ai_usage(
    p_company_id UUID, p_user_id UUID, p_task TEXT, p_provider TEXT, p_model TEXT,
    p_input_tokens BIGINT, p_output_tokens BIGINT, p_cache_write_tokens BIGINT, p_cache_read_tokens BIGINT,
    p_cost_micro_usd BIGINT
) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $fn$
BEGIN
    INSERT INTO ai_usage_events(company_id, task, provider, model, input_tokens, output_tokens,
                                cache_write_tokens, cache_read_tokens, cost_micro_usd)
    VALUES (p_company_id, p_task, p_provider, p_model, p_input_tokens, p_output_tokens,
            p_cache_write_tokens, p_cache_read_tokens, p_cost_micro_usd);
    INSERT INTO ai_usage_monthly AS m (company_id, month, task, model, calls, cost_micro_usd)
    VALUES (p_company_id, date_trunc('month', now() AT TIME ZONE 'UTC')::DATE, p_task, p_model, 1, p_cost_micro_usd)
    ON CONFLICT (company_id, month, task, model)
    DO UPDATE SET calls = m.calls + 1, cost_micro_usd = m.cost_micro_usd + EXCLUDED.cost_micro_usd;
    -- Scheduled work has no person. A person outside the company is ignored.
    INSERT INTO ai_usage_user_monthly AS u (company_id, month, user_id, calls, cost_micro_usd)
    SELECT p_company_id, date_trunc('month', now() AT TIME ZONE 'UTC')::DATE, id, 1, p_cost_micro_usd
      FROM users WHERE id = p_user_id AND company_id = p_company_id
    ON CONFLICT (company_id, month, user_id)
    DO UPDATE SET calls = u.calls + 1, cost_micro_usd = u.cost_micro_usd + EXCLUDED.cost_micro_usd;
END $fn$;

CREATE OR REPLACE FUNCTION get_ai_spend(p_company_id UUID) RETURNS JSONB
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $fn$
    SELECT jsonb_build_object(
        'spent_micro_usd', COALESCE((SELECT sum(cost_micro_usd)::BIGINT FROM ai_usage_monthly
            WHERE company_id = p_company_id AND month = date_trunc('month', now() AT TIME ZONE 'UTC')::DATE), 0),
        'monthly_limit_usd', (SELECT monthly_limit_usd::TEXT FROM ai_spending_limits WHERE company_id = p_company_id));
$fn$;

ALTER TABLE ai_usage_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_usage_monthly ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_usage_user_monthly ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_spending_limits ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON ai_usage_events, ai_usage_monthly, ai_usage_user_monthly, ai_spending_limits FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON ai_usage_events, ai_usage_monthly, ai_usage_user_monthly, ai_spending_limits TO service_role;
REVOKE ALL ON FUNCTION record_ai_usage(UUID, UUID, TEXT, TEXT, TEXT, BIGINT, BIGINT, BIGINT, BIGINT, BIGINT) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION get_ai_spend(UUID) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION record_ai_usage(UUID, UUID, TEXT, TEXT, TEXT, BIGINT, BIGINT, BIGINT, BIGINT, BIGINT) TO service_role;
GRANT EXECUTE ON FUNCTION get_ai_spend(UUID) TO service_role;
