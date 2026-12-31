-- Lion BI pricing tiers (2026-12-21) and plan -> feature entitlements.
--
-- Additive only. Prices are stored as integer US cents (exact money); the
-- legacy numeric(10,2) dollar columns are kept in step for older readers.
-- Stripe price IDs are NOT seeded here: they come from deployment
-- configuration (STRIPE_PRICE_<PLAN>_<PERIOD>), never from a migration.
--
--   starter       $299/mo   distributors,  $1M-$3M annual revenue
--   professional  $599/mo   importers,     $3M-$10M, full logistics pipeline
--   enterprise    $999-$1,499/mo           $10M-$50M+ (priced by volume)
--
-- The legacy 'growth' plan stays (existing subscriptions reference it) but is
-- hidden from the public plan list. The application enforces entitlements
-- from app/services/entitlements.py; tests assert this seed matches it.
begin;

alter table public.subscription_plans
  add column if not exists price_monthly_cents bigint,
  add column if not exists price_monthly_max_cents bigint,
  add column if not exists price_yearly_cents bigint,
  add column if not exists revenue_band_min_cents bigint,
  add column if not exists revenue_band_max_cents bigint,
  add column if not exists audience text,
  add column if not exists max_locations integer,
  add column if not exists is_public boolean not null default true,
  add column if not exists sort_order integer not null default 100;

do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'subscription_plans_cents_nonnegative'
      and conrelid = 'public.subscription_plans'::regclass
  ) then
    alter table public.subscription_plans
      add constraint subscription_plans_cents_nonnegative check (
        coalesce(price_monthly_cents, 0) >= 0
        and coalesce(price_yearly_cents, 0) >= 0
        and (price_monthly_max_cents is null
             or price_monthly_max_cents >= coalesce(price_monthly_cents, 0))
        and coalesce(revenue_band_min_cents, 0) >= 0
        and (revenue_band_max_cents is null
             or revenue_band_max_cents > coalesce(revenue_band_min_cents, 0))
      );
  end if;
end $$;

insert into public.subscription_plans (
  id, name, price_monthly_usd, price_yearly_usd, max_users, max_skus, features,
  price_monthly_cents, price_monthly_max_cents, price_yearly_cents,
  revenue_band_min_cents, revenue_band_max_cents, audience, max_locations,
  is_public, sort_order
) values
  ('starter', 'Starter', 299.00, 2990.00, 5, 1000,
   '["QuickBooks sync","Lola AI chat","Dashboard","Morning briefing","Inventory alerts","Sales insights","Email inbox"]',
   29900, null, 299000, 100000000, 300000000,
   'Distributors with $1M-$3M annual revenue', 1, true, 10),
  ('professional', 'Professional', 599.00, 5990.00, 15, 5000,
   '["Everything in Starter","Full logistics pipeline","Purchasing and receiving","Proactive intelligence","Workflow automation","QuickBooks Desktop helper","Finance workspace"]',
   59900, null, 599000, 300000000, 1000000000,
   'Importers with $3M-$10M annual revenue', 3, true, 20),
  ('enterprise', 'Enterprise', 999.00, 9990.00, 100, 50000,
   '["Everything in Professional","Compliance and price posting","Multi-location","API access","Computer use","WhatsApp","Dedicated support"]',
   99900, 149900, 999000, 1000000000, null,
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

-- Legacy plan: keep the row for existing subscriptions, hide it from sale.
update public.subscription_plans
   set is_public = false,
       sort_order = 90,
       price_monthly_cents = coalesce(price_monthly_cents, round(price_monthly_usd * 100)::bigint),
       price_yearly_cents = coalesce(price_yearly_cents, round(price_yearly_usd * 100)::bigint),
       max_locations = coalesce(max_locations, 3)
 where id = 'growth';

create table if not exists public.plan_entitlements (
  plan_id text not null references public.subscription_plans(id) on delete cascade,
  feature_key text not null check (feature_key ~ '^[a-z][a-z0-9_]{1,63}$'),
  created_at timestamptz not null default now(),
  primary key (plan_id, feature_key)
);

-- Catalog data is backend-only, like subscription_plans. No anon or
-- authenticated policy is created, so RLS fails closed for end users.
alter table public.plan_entitlements enable row level security;
revoke all on table public.plan_entitlements from public, anon, authenticated;
grant select, insert, update, delete on table public.plan_entitlements to service_role;

delete from public.plan_entitlements
 where plan_id in ('starter', 'professional', 'enterprise', 'growth');

insert into public.plan_entitlements (plan_id, feature_key)
select p.plan_id, f.feature_key
from (values ('starter'), ('professional'), ('enterprise'), ('growth')) as p(plan_id)
cross join lateral (
  select unnest(case p.plan_id
    when 'starter' then array[
      'qb_sync', 'ai_chat', 'dashboard', 'morning_briefing', 'inventory_alerts',
      'insights_reports', 'email_inbox']
    when 'professional' then array[
      'qb_sync', 'ai_chat', 'dashboard', 'morning_briefing', 'inventory_alerts',
      'insights_reports', 'email_inbox',
      'logistics_pipeline', 'purchasing', 'proactive_intelligence',
      'workflow_automation', 'qb_desktop', 'finance_workspace']
    when 'growth' then array[
      'qb_sync', 'ai_chat', 'dashboard', 'morning_briefing', 'inventory_alerts',
      'insights_reports', 'email_inbox',
      'logistics_pipeline', 'purchasing', 'proactive_intelligence',
      'workflow_automation', 'qb_desktop', 'finance_workspace']
    when 'enterprise' then array[
      'qb_sync', 'ai_chat', 'dashboard', 'morning_briefing', 'inventory_alerts',
      'insights_reports', 'email_inbox',
      'logistics_pipeline', 'purchasing', 'proactive_intelligence',
      'workflow_automation', 'qb_desktop', 'finance_workspace',
      'compliance', 'multi_location', 'api_access', 'computer_use',
      'whatsapp', 'dedicated_support']
  end) as feature_key
) as f
where exists (select 1 from public.subscription_plans s where s.id = p.plan_id)
on conflict do nothing;

commit;
