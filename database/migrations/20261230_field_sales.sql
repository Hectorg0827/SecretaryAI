-- Server only. Account keys are local to the company's accounting source.
create table public.field_settings (
 company_id uuid not null references public.companies(id),
 kind text not null check(kind in ('team','license','product','location')),
 ref text not null,
 data jsonb not null,
 primary key(company_id,kind,ref)
);
create table public.field_visits (
 company_id uuid not null references public.companies(id),
 id uuid not null,
 account text not null,
 author uuid not null references public.users(id),
 created_at timestamptz not null default now(),
 data jsonb not null,
 primary key(company_id,id)
);
create index field_visits_history on public.field_visits(company_id,account,created_at desc);
alter table public.field_settings enable row level security;
alter table public.field_visits enable row level security;
revoke all on public.field_settings, public.field_visits from public, anon, authenticated;
grant select,insert,update on public.field_settings to service_role;
grant select,insert on public.field_visits to service_role;
