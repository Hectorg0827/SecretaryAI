-- Per-company industry package for Lola (app/industry_modules).
-- NULL means the platform default (wholesale_distribution). The application
-- accepts only registered module slugs; the database only checks the shape,
-- so adding a new industry module never needs a schema change.
alter table public.companies
  add column if not exists industry_module text;

do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'companies_industry_module_slug'
      and conrelid = 'public.companies'::regclass
  ) then
    alter table public.companies
      add constraint companies_industry_module_slug
      check (industry_module is null or industry_module ~ '^[a-z][a-z0-9_]{1,63}$');
  end if;
end $$;
