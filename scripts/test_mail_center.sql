-- Run only against the disposable database after the mail center migration.
\set ON_ERROR_STOP 1
BEGIN;
DO $test$
DECLARE
 tenant uuid := gen_random_uuid();
 other uuid := gen_random_uuid();
 actor uuid := gen_random_uuid();
 source_id uuid := gen_random_uuid();
 work_id uuid;
 tab text;
BEGIN
 INSERT INTO public.companies(id,name) VALUES (tenant,'Mail A'), (other,'Mail B');
 INSERT INTO public.users(id,company_id,email,hashed_password,role,is_active)
 VALUES (actor,tenant,'mail-test@example.invalid','unusable','owner',true);
 INSERT INTO public.email_triage(id,company_id,provider,provider_message_id,category,confidence,
   method,priority,matters,suggested_action)
 VALUES (source_id,tenant,'gmail','m1','order',1,'keyword_rule','high',true,'{}');
 INSERT INTO public.mail_monitor_settings(company_id,user_id,monitoring,level) VALUES (tenant,actor,true,4);
 INSERT INTO public.mail_actions(company_id,triage_id,kind,details)
 VALUES (tenant,source_id,'order','{"priority":"high"}') RETURNING id INTO work_id;
 IF (SELECT assigned_to FROM public.mail_actions WHERE id=work_id) IS DISTINCT FROM actor THEN
   RAISE EXCEPTION 'routing failed';
 END IF;
 UPDATE public.mail_actions SET assigned_to=NULL,snooze_until=current_date+2 WHERE id=work_id;
 INSERT INTO public.mail_actions(company_id,triage_id,kind,details)
 VALUES (tenant,source_id,'order','{"priority":"high"}')
 ON CONFLICT (company_id,triage_id,kind) DO UPDATE SET details=excluded.details;
 IF NOT EXISTS (SELECT FROM public.mail_actions WHERE id=work_id AND assigned_to IS NULL
                AND snooze_until=current_date+2) THEN RAISE EXCEPTION 'human decision lost on replay'; END IF;
 IF (SELECT count(*) FROM public.mail_activity WHERE action_id=work_id) <> 2 THEN
   RAISE EXCEPTION 'audit history duplicated or missing';
 END IF;
 BEGIN
   INSERT INTO public.mail_actions(company_id,triage_id,kind,details) VALUES(other,source_id,'order','{}');
   RAISE EXCEPTION 'foreign company source allowed';
 EXCEPTION WHEN foreign_key_violation THEN NULL;
 END;
 UPDATE public.email_triage SET status='done',reviewed_by=actor WHERE id=source_id;
 IF NOT EXISTS (SELECT FROM public.mail_activity WHERE action_id=work_id AND event='done' AND mail_activity.actor IS NOT NULL)
 THEN RAISE EXCEPTION 'source closure did not reach ledger'; END IF;
 FOREACH tab IN ARRAY ARRAY['mail_actions','mail_monitor_settings','mail_activity'] LOOP
   IF has_table_privilege('authenticated',tab,'SELECT') OR has_table_privilege('anon',tab,'INSERT')
      OR has_table_privilege('service_role',tab,'DELETE') THEN RAISE EXCEPTION 'unsafe grants %',tab; END IF;
 END LOOP;
END $test$;
ROLLBACK;
