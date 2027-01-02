\set ON_ERROR_STOP on
BEGIN;
DO $test$
DECLARE a uuid; b uuid; u uuid; oid uuid; blocked boolean;
BEGIN
 INSERT INTO public.companies(name) VALUES ('Recall test A') RETURNING id INTO a;
 INSERT INTO public.companies(name) VALUES ('Recall test B') RETURNING id INTO b;
 INSERT INTO public.users(company_id,email,hashed_password,role)
   VALUES (a,'recall-test@example.invalid','hash','owner') RETURNING id INTO u;
 INSERT INTO public.inventory_lot_movements(company_id,movement_type,sku,lot_code,quantity_cases,occurred_on,
       supplier_id,receipt_ref,source_system,idempotency_key)
 VALUES(a,'receipt','SKU','LOT',10,current_date,'supplier','R','user_confirmed','receipt-a'),
       (b,'receipt','SKU','LOT',10,current_date,'supplier','R','user_confirmed','receipt-b'),
       (a,'receipt','SKU','OTHER',10,current_date,'supplier','R','user_confirmed','receipt-other');
 INSERT INTO public.compliance_recalls(company_id,sku,lot_code,reason,opened_by)
 VALUES(a,'sku','lot','Synthetic quarantine test',u);
 blocked := false;
 BEGIN
   INSERT INTO public.inventory_lot_movements(company_id,movement_type,sku,lot_code,quantity_cases,occurred_on,
       customer_id,invoice_ref,source_system,idempotency_key)
   VALUES(a,'sale_allocation','SKU','LOT',1,current_date,'C','I','user_confirmed','sale-a');
 EXCEPTION WHEN check_violation THEN
   IF SQLERRM NOT LIKE '%active recall quarantine%' THEN RAISE; END IF;
   blocked := true;
 END;
 IF NOT blocked THEN RAISE EXCEPTION 'Recalled lot allocation was accepted'; END IF;
 INSERT INTO public.inventory_lot_movements(company_id,movement_type,sku,lot_code,quantity_cases,occurred_on,
       customer_id,invoice_ref,source_system,idempotency_key)
 VALUES(b,'sale_allocation','SKU','LOT',1,current_date,'C','I','user_confirmed','sale-b'),
       (a,'sale_allocation','SKU','OTHER',1,current_date,'C','I','user_confirmed','sale-other');
 INSERT INTO public.order_queue(company_id,source,source_ref,status,lines)
 VALUES(a,'manual','dispatch-a','scheduled','[{"sku":"SKU","qty":"1"}]') RETURNING id INTO oid;
 blocked := false;
 BEGIN
   UPDATE public.order_queue SET status='shipped' WHERE id=oid;
 EXCEPTION WHEN check_violation THEN
   IF SQLERRM NOT LIKE '%active recall quarantine%' THEN RAISE; END IF;
   blocked := true;
 END;
 IF NOT blocked OR (SELECT status FROM public.order_queue WHERE id=oid) <> 'scheduled' THEN
    RAISE EXCEPTION 'Recall dispatch did not fail atomically';
 END IF;
 INSERT INTO public.order_queue(company_id,source,source_ref,status,lines)
 VALUES(b,'manual','dispatch-b','shipped','[{"sku":"SKU","qty":"1"}]');
END;
$test$;
ROLLBACK;
