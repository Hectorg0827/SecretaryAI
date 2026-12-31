-- Lion BI pricing update (2026-12-22), approved by the owner.
--
-- Additive data change only: no table, column, policy or grant changes.
-- Prices are integer US cents (exact money); the legacy numeric(10,2) dollar
-- columns are kept in step. Yearly = 10 x monthly (two months free).
-- Stripe price IDs are NOT seeded here: they come from deployment
-- configuration (STRIPE_PRICE_<PLAN>_<PERIOD>), never from a migration.
--
--   starter       $399/mo     (was $299)
--   professional  $699/mo     (was $599)
--   enterprise    $1,099-$1,599/mo (was $999-$1,499)
--
-- Plan contents: QuickBooks Desktop helper is now in every plan, and
-- WhatsApp moves from Enterprise down to Professional. The legacy 'growth'
-- plan keeps the Professional feature set and its old price.
-- app/services/entitlements.py is the source of truth; tests assert this
-- seed matches it.
begin;

insert into public.subscription_plans (
  id, name, price_monthly_usd, price_yearly_usd, max_users, max_skus, features,
  price_monthly_cents, price_monthly_max_cents, price_yearly_cents,
  revenue_band_min_cents, revenue_band_max_cents, audience, max_locations,
  is_public, sort_order
) values
  ('starter', 'Starter', 399.00, 3990.00, 5, 1000,
   '["QuickBooks sync","Lola AI chat","Dashboard","Morning briefing","Inventory alerts","Sales insights","Email inbox","QuickBooks Desktop helper"]',
   39900, null, 399000, 100000000, 300000000,
   'Distributors with $1M-$3M annual revenue', 1, true, 10),
  ('professional', 'Professional', 699.00, 6990.00, 15, 5000,
   '["Everything in Starter","Full logistics pipeline","Purchasing and receiving","Proactive intelligence","Workflow automation","Finance workspace","WhatsApp"]',
   69900, null, 699000, 300000000, 1000000000,
   'Importers with $3M-$10M annual revenue', 3, true, 20),
  ('enterprise', 'Enterprise', 1099.00, 10990.00, 100, 50000,
   '["Everything in Professional","Compliance and price posting","Multi-location","API access","Computer use","Dedicated support"]',
   109900, 159900, 1099000, 1000000000, null,
   'Importers and distributors with $10M-$50M+ annual revenue', 25, true, 30)
on conflict (id) do update set
  name = excluded.name,
  price_monthly_usd = excluded.price_monthly_usd,
  price_yearly_usd = excluded.price_yearly_usd,
  max_users = excluded.max_users,
  max_skus = excluded.max_skus,
  features = excluded.features,
  price_monthly_cents = excluded.price_monthly_cents,
  price_monthly_max_cents = excluded.price_monthly_max_cents,
  price_yearly_cents = excluded.price_yearly_cents,
  revenue_band_min_cents = excluded.revenue_band_min_cents,
  revenue_band_max_cents = excluded.revenue_band_max_cents,
  audience = excluded.audience,
  max_locations = excluded.max_locations,
  is_public = excluded.is_public,
  sort_order = excluded.sort_order;

delete from public.plan_entitlements
 where plan_id in ('starter', 'professional', 'enterprise', 'growth');

insert into public.plan_entitlements (plan_id, feature_key)
select p.plan_id, f.feature_key
from (values ('starter'), ('professional'), ('enterprise'), ('growth')) as p(plan_id)
cross join lateral (
  select unnest(case p.plan_id
    when 'starter' then array[
      'qb_sync', 'ai_chat', 'dashboard', 'morning_briefing', 'inventory_alerts',
      'insights_reports', 'email_inbox', 'qb_desktop']
    when 'professional' then array[
      'qb_sync', 'ai_chat', 'dashboard', 'morning_briefing', 'inventory_alerts',
      'insights_reports', 'email_inbox', 'qb_desktop',
      'logistics_pipeline', 'purchasing', 'proactive_intelligence',
      'workflow_automation', 'finance_workspace', 'whatsapp']
    when 'growth' then array[
      'qb_sync', 'ai_chat', 'dashboard', 'morning_briefing', 'inventory_alerts',
      'insights_reports', 'email_inbox', 'qb_desktop',
      'logistics_pipeline', 'purchasing', 'proactive_intelligence',
      'workflow_automation', 'finance_workspace', 'whatsapp']
    when 'enterprise' then array[
      'qb_sync', 'ai_chat', 'dashboard', 'morning_briefing', 'inventory_alerts',
      'insights_reports', 'email_inbox', 'qb_desktop',
      'logistics_pipeline', 'purchasing', 'proactive_intelligence',
      'workflow_automation', 'finance_workspace', 'whatsapp',
      'compliance', 'multi_location', 'api_access', 'computer_use',
      'dedicated_support']
  end) as feature_key
) as f
where exists (select 1 from public.subscription_plans s where s.id = p.plan_id)
on conflict do nothing;

commit;
