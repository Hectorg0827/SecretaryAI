-- Only the server may touch a person's Google Meet key.
DO $t$
BEGIN
    IF has_table_privilege('authenticated', 'public.google_meet_connections', 'SELECT')
       OR has_table_privilege('anon', 'public.google_meet_connections', 'SELECT') THEN
        RAISE EXCEPTION 'app users can read Google Meet keys';
    END IF;
    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.google_meet_connections'::regclass) THEN
        RAISE EXCEPTION 'row level security is off';
    END IF;
    IF NOT has_table_privilege('service_role', 'public.google_meet_connections', 'SELECT, INSERT, UPDATE, DELETE') THEN
        RAISE EXCEPTION 'the server cannot use the table';
    END IF;
END
$t$;
