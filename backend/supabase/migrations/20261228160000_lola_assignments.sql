-- Shared between owners and managers through the paid leadership API only.
create table public.lola_assignments (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references public.companies(id) on delete cascade,
  created_by uuid not null,
  kind text not null check (kind in ('goal','invoice','claim')),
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
