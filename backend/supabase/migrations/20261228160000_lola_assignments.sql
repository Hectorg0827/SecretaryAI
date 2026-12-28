-- Shared between owners and managers through the paid leadership API only.
create table public.lola_assignments (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references public.companies(id) on delete cascade,
  created_by uuid not null,
  kind text not null check (kind in ('goal','invoice','claim','investigation')),
  source_id text not null check (length(source_id) between 1 and 200),
  title text not null check (length(title) between 1 and 300),
  source_context jsonb not null default '{}',
  due_on date,
  mode text not null default 'recommend' check (mode in ('observe','recommend','draft')),
  note text not null default '' check (length(note) <= 400),
  cadence_hours integer not null check (cadence_hours in (6,24,168)),
  state text not null default 'active' check (state in ('proposed','active','paused','verified','closed')),
  revision integer not null default 0,
  next_check timestamptz default now(),
  checked_at timestamptz,
  finding jsonb not null default '{}',
  history jsonb not null default '[]' check (jsonb_array_length(history) <= 30),
  created_at timestamptz not null default now()
);
create unique index lola_one_open_source on public.lola_assignments(company_id,kind,source_id)
  where state in ('proposed','active','paused');
create index lola_due on public.lola_assignments(company_id,next_check) where state='active';
alter table public.lola_assignments enable row level security;
revoke all on public.lola_assignments from public, anon, authenticated;
grant select,insert,update on public.lola_assignments to service_role;

create table public.lola_preferences (
  company_id uuid not null references public.companies(id) on delete cascade,
  user_id uuid not null references public.users(id) on delete cascade,
  settings jsonb not null,
  primary key(company_id,user_id)
);
alter table public.lola_preferences enable row level security;
revoke all on public.lola_preferences from public, anon, authenticated;
grant select,insert,update,delete on public.lola_preferences to service_role;

-- Only the trusted server can submit a revalidated, explicitly approved match.
-- Lock the assignment and claim together. Concurrent approvals cannot double post.
create function public.confirm_lola_claim(p_company uuid, p_actor uuid, p_assignment uuid,
  p_revision integer, p_match jsonb) returns jsonb language plpgsql security definer
  set search_path = public, pg_temp as $$
declare
  a public.lola_assignments%rowtype;
  c public.bill_back_claims%rowtype;
  outcome jsonb;
  amt numeric;
begin
  perform 1 from public.users where company_id=p_company and id=p_actor
    and is_active and role in ('owner','manager') for share;
  if not found then raise exception 'Access denied'; end if;
  select * into strict a from public.lola_assignments where company_id=p_company
    and id=p_assignment and kind='claim' and state='active' and mode='draft'
    and revision=p_revision and finding->'match'=p_match and checked_at >= now()-interval '24 hours'
    for update;
  select * into strict c from public.bill_back_claims where company_id=p_company
    and id=a.source_id::uuid and status in ('sent','approved','part_paid')
    and supplier_ref=p_match->>'supplier' and claim_number=p_match->>'claim_number'
    and settlement_method=p_match->>'method' for update;
  amt := (p_match->>'amount')::numeric;
  if amt is null or amt <= 0 or amt <> c.claimed_amount-c.received_amount
     or coalesce(c.approved_amount,c.claimed_amount) <> c.claimed_amount
     or nullif(btrim(p_match->>'quickbooks_id'),'') is null then
    raise exception 'Review updated claim';
  end if;
  outcome := public.settle_bill_back_claim(p_company,c.id,p_actor,p_match->>'method',amt,
    p_match->>'reference',(p_match->>'received_on')::date,false,p_match->>'quickbooks_id',amt);
  if outcome->>'status' is distinct from 'paid' then raise exception 'Settlement not verified'; end if;
  update public.lola_assignments set revision=revision+1, state='verified', next_check=null,
    finding=jsonb_build_object('code','reimbursed','attention',false,'actual',outcome->>'received_amount','target',c.claimed_amount::text),
    checked_at=now(), history=jsonb_build_array(jsonb_build_object('action','settled','actor',p_actor,'at',now(),
      'reference',p_match->>'reference','amount',amt)) || (history - 29)
    where id=a.id and company_id=p_company;
  return outcome;
end $$;
revoke all on function public.confirm_lola_claim(uuid,uuid,uuid,integer,jsonb) from public,anon,authenticated;
grant execute on function public.confirm_lola_claim(uuid,uuid,uuid,integer,jsonb) to service_role;
