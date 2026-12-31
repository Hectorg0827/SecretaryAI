BEGIN;
ALTER TABLE public.email_triage
 ADD COLUMN IF NOT EXISTS direction text NOT NULL DEFAULT 'received' CHECK(direction IN ('sent','received')),
 ADD COLUMN IF NOT EXISTS recipient_email text NOT NULL DEFAULT '',
 ADD COLUMN IF NOT EXISTS extracted_text text NOT NULL DEFAULT '';

CREATE TABLE public.mail_monitor_settings (
 company_id uuid PRIMARY KEY REFERENCES public.companies(id) ON DELETE CASCADE,
 user_id uuid NOT NULL,
 monitoring boolean NOT NULL DEFAULT false,
 level smallint NOT NULL DEFAULT 1 CHECK(level BETWEEN 1 AND 4),
 last_sync timestamptz,
 last_error text
);

CREATE TABLE public.mail_actions (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 company_id uuid NOT NULL,
 triage_id uuid NOT NULL,
 kind text NOT NULL,
 details jsonb NOT NULL CHECK(jsonb_typeof(details)='object'),
 status text NOT NULL DEFAULT 'open' CHECK(status IN ('open','done','dismissed')),
 assigned_to uuid,
 snooze_until date,
 changed_by uuid,
 created_at timestamptz NOT NULL DEFAULT now(),
 changed_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(company_id,triage_id) REFERENCES public.email_triage(company_id,id) ON DELETE CASCADE,
 UNIQUE(company_id,triage_id,kind)
);
CREATE INDEX mail_actions_queue ON public.mail_actions(company_id,status,created_at DESC);

CREATE TABLE public.mail_activity (
 company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
 action_id uuid,
 actor uuid,
 event text NOT NULL,
 changes jsonb NOT NULL,
 recorded_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX mail_activity_month ON public.mail_activity(company_id,recorded_at);
ALTER TABLE public.mail_monitor_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.mail_actions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.mail_activity ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.mail_actions,public.mail_monitor_settings,public.mail_activity FROM PUBLIC,anon,authenticated;
GRANT SELECT,INSERT,UPDATE ON public.mail_actions,public.mail_monitor_settings TO service_role;
GRANT SELECT,INSERT ON public.mail_activity TO service_role;

-- Keep every decision and its audit record in one transaction. Never copy bodies.
CREATE FUNCTION public.log_mail_action() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
 IF TG_OP='INSERT' OR (NEW.status,NEW.assigned_to,NEW.snooze_until) IS DISTINCT FROM
                        (OLD.status,OLD.assigned_to,OLD.snooze_until) THEN
  INSERT INTO public.mail_activity(company_id,action_id,actor,event,changes)
  VALUES (NEW.company_id,NEW.id,NEW.changed_by,CASE WHEN TG_OP='INSERT' THEN 'detected' ELSE NEW.status END,
          jsonb_build_object('assigned_to',NEW.assigned_to,'snooze_until',NEW.snooze_until,'kind',NEW.kind));
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER mail_action_log AFTER INSERT OR UPDATE ON public.mail_actions
 FOR EACH ROW EXECUTE FUNCTION public.log_mail_action();

-- Closing an entire source message also closes its open actions. A single
-- action can be resolved without losing other issues raised by that message.
CREATE FUNCTION public.close_mail_source() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
 UPDATE public.mail_actions SET status=NEW.status,changed_at=now(),changed_by=NEW.reviewed_by,snooze_until=NULL
 WHERE company_id=NEW.company_id AND triage_id=NEW.id AND status='open';
 RETURN NEW;
END $$;
CREATE TRIGGER mail_source_closed AFTER UPDATE OF status ON public.email_triage
 FOR EACH ROW WHEN (NEW.status IN ('dismissed','done')) EXECUTE FUNCTION public.close_mail_source();
-- The only level-four rule is internal routing of new high-priority actions.
-- Conflict updates never replace an assignment, including a manual unassignment.
CREATE FUNCTION public.route_mail_action() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
 IF NEW.details->>'priority'='high' THEN
  SELECT s.user_id INTO NEW.assigned_to FROM public.mail_monitor_settings s
  JOIN public.users u ON u.company_id=s.company_id AND u.id=s.user_id
  WHERE s.company_id=NEW.company_id AND s.monitoring AND s.level=4
    AND u.is_active AND u.role='owner';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER route_new_mail_action BEFORE INSERT ON public.mail_actions
 FOR EACH ROW EXECUTE FUNCTION public.route_mail_action();

CREATE FUNCTION public.log_mail_settings() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
 INSERT INTO public.mail_activity(company_id,actor,event,changes)
 VALUES (NEW.company_id,NEW.user_id,'settings',
         jsonb_build_object('monitoring',NEW.monitoring,'level',NEW.level));
 RETURN NEW;
END $$;
CREATE TRIGGER mail_settings_log AFTER INSERT OR UPDATE OF monitoring,level,user_id
 ON public.mail_monitor_settings FOR EACH ROW EXECUTE FUNCTION public.log_mail_settings();
COMMIT;
