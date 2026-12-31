-- Public-license reference catalog, accessible only through the trusted API.
BEGIN;
CREATE TABLE IF NOT EXISTS public.field_nj_snapshots (
    source_date date PRIMARY KEY,
    source_url text NOT NULL,
    row_count integer NOT NULL CHECK (row_count > 0),
    imported_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS public.field_nj_licenses (
    source_date date NOT NULL REFERENCES public.field_nj_snapshots(source_date),
    permit text NOT NULL CHECK (permit ~ '^[A-Za-z0-9-]{1,40}$'),
    name text NOT NULL,
    street text NOT NULL,
    city text NOT NULL,
    zip text NOT NULL CHECK (zip ~ '^[0-9]{5}$'),
    category text NOT NULL CHECK (category IN ('Package retail','Grocery retail','On-premise')),
    license_type text NOT NULL,
    expiry date NOT NULL,
    lat double precision NOT NULL CHECK (lat BETWEEN 38.8 AND 41.5),
    lon double precision NOT NULL CHECK (lon BETWEEN -75.7 AND -73.8),
    PRIMARY KEY (source_date, permit)
);
CREATE INDEX IF NOT EXISTS field_nj_location_idx ON public.field_nj_licenses(source_date, lat, lon);
ALTER TABLE public.field_nj_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.field_nj_licenses ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.field_nj_snapshots, public.field_nj_licenses FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT ON public.field_nj_snapshots, public.field_nj_licenses TO service_role;
COMMIT;
