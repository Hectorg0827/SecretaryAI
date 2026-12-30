-- Run only against the disposable database after the bill back requests migration.
\set ON_ERROR_STOP 1
BEGIN;
DO $test$
DECLARE
 tenant uuid := gen_random_uuid();
 other uuid := gen_random_uuid();
 req uuid;
 claim uuid;
BEGIN
 INSERT INTO public.companies(id,name) VALUES (tenant,'Claims A'),(other,'Claims B');
 INSERT INTO public.bill_back_settings(company_id) VALUES (tenant);
 IF EXISTS (SELECT FROM public.bill_back_settings WHERE company_id=tenant AND (read_email OR send_on)) THEN
   RAISE EXCEPTION 'bill back requests must start switched off'; END IF;
 INSERT INTO public.bill_back_requests(company_id,source,source_ref,asked) VALUES (tenant,'email','m1','{}') RETURNING id INTO req;
 BEGIN
   INSERT INTO public.bill_back_documents(company_id,request_id,file_name,mime,size_bytes,sha256,storage_key)
     VALUES (other,req,'x.pdf','application/pdf',5,repeat('a',64),'k');
   RAISE EXCEPTION 'document of another company allowed';
 EXCEPTION WHEN foreign_key_violation THEN NULL; END;
 INSERT INTO public.bill_back_claims(company_id,claim_number,supplier_ref,title,period_start,period_end,settlement_method,terms,evidence,cases,claimed_amount,request_id)
   VALUES (tenant,'BB-0000000A','Norte','P','2026-12-01','2026-12-02','check','{}','[]',1,10,req) RETURNING id INTO claim;
 BEGIN
   INSERT INTO public.bill_back_claims(company_id,claim_number,supplier_ref,title,period_start,period_end,settlement_method,terms,evidence,cases,claimed_amount,request_id)
     VALUES (tenant,'BB-0000000B',' norte','P','2026-12-01','2026-12-02','check','{}','[]',1,10,req);
   RAISE EXCEPTION 'one request billed a supplier twice';
 EXCEPTION WHEN unique_violation THEN NULL; END;
 BEGIN
   UPDATE public.bill_back_claims SET qb_state='sent' WHERE id=claim;
   RAISE EXCEPTION 'sent without an invoice allowed';
 EXCEPTION WHEN check_violation THEN NULL; END;
 SET LOCAL ROLE service_role;
 UPDATE public.bill_back_claims SET qb_state='sending', qb_files='{"a":"1"}' WHERE id=claim;
 BEGIN
   UPDATE public.bill_back_claims SET claimed_amount=99 WHERE id=claim;
   RAISE EXCEPTION 'amount could be rewritten';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 RESET ROLE;
 IF has_table_privilege('authenticated','public.bill_back_requests','SELECT') OR has_table_privilege('anon','public.bill_back_documents','SELECT')
    OR has_table_privilege('service_role','public.bill_back_documents','DELETE') THEN
   RAISE EXCEPTION 'unsafe grants'; END IF;
END $test$;
ROLLBACK;
