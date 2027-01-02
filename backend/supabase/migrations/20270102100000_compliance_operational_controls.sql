-- Recall quarantine at the database boundary, including concurrent recall opening.
-- Same tenant + normalized SKU lock taken by recall, allocation and dispatch.
CREATE OR REPLACE FUNCTION public.lock_compliance_recall_sku(p_company uuid, p_sku text)
RETURNS void LANGUAGE sql SET search_path = pg_catalog, pg_temp AS $lock$
 SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(
    'compliance-recall:' || p_company::text || ':' || upper(btrim(p_sku)), 0));
$lock$;
REVOKE ALL ON FUNCTION public.lock_compliance_recall_sku(uuid,text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.lock_compliance_recall_sku(uuid,text) TO service_role;

CREATE OR REPLACE FUNCTION public.guard_compliance_recall_scope()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $recall$
BEGIN
 IF TG_OP = 'UPDATE' THEN
    IF NEW.company_id IS DISTINCT FROM OLD.company_id OR NEW.sku IS DISTINCT FROM OLD.sku
       OR NEW.lot_code IS DISTINCT FROM OLD.lot_code THEN
       RAISE EXCEPTION 'recall scope cannot be changed' USING ERRCODE='check_violation';
    END IF;
 END IF;
 PERFORM public.lock_compliance_recall_sku(NEW.company_id, NEW.sku);
 RETURN NEW;
END;
$recall$;
DROP TRIGGER IF EXISTS trg_compliance_recall_scope ON public.compliance_recalls;
CREATE TRIGGER trg_compliance_recall_scope
 BEFORE INSERT OR UPDATE ON public.compliance_recalls
 FOR EACH ROW EXECUTE FUNCTION public.guard_compliance_recall_scope();

CREATE OR REPLACE FUNCTION public.guard_recalled_lot_allocation()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $allocation$
BEGIN
 IF NEW.movement_type <> 'sale_allocation' THEN RETURN NEW; END IF;
 PERFORM public.lock_compliance_recall_sku(NEW.company_id, NEW.sku);
 IF EXISTS (SELECT 1 FROM public.inventory_lot_movements m WHERE m.company_id = NEW.company_id
            AND m.idempotency_key = NEW.idempotency_key) THEN RETURN NEW; END IF;
 IF EXISTS (SELECT 1 FROM public.compliance_recalls r WHERE r.company_id = NEW.company_id
           AND upper(btrim(r.sku)) = upper(btrim(NEW.sku))
           AND upper(btrim(r.lot_code)) = upper(btrim(NEW.lot_code)) AND r.status <> 'closed') THEN
   RAISE EXCEPTION 'active recall quarantine prevents lot allocation' USING ERRCODE='check_violation';
 END IF;
 RETURN NEW;
END;
$allocation$;
DROP TRIGGER IF EXISTS trg_inventory_lot_movements_recall ON public.inventory_lot_movements;
CREATE TRIGGER trg_inventory_lot_movements_recall
 BEFORE INSERT ON public.inventory_lot_movements
 FOR EACH ROW EXECUTE FUNCTION public.guard_recalled_lot_allocation();

-- The order queue has no verified lot assignment at dispatch, so an active
-- recall on any line SKU holds the entire order. Do not silently clear it.
CREATE OR REPLACE FUNCTION public.guard_order_dispatch_recall()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $dispatch$
DECLARE item text;
BEGIN
 IF NEW.status <> 'shipped' OR (TG_OP = 'UPDATE' AND OLD.status = 'shipped') THEN RETURN NEW; END IF;
 FOR item IN SELECT DISTINCT upper(btrim(l->>'sku')) FROM jsonb_array_elements(NEW.lines) l ORDER BY 1 LOOP
    PERFORM public.lock_compliance_recall_sku(NEW.company_id, item);
    IF EXISTS (SELECT 1 FROM public.compliance_recalls r WHERE r.company_id = NEW.company_id
               AND upper(btrim(r.sku)) = item AND r.status <> 'closed') THEN
      RAISE EXCEPTION 'active recall quarantine prevents dispatch' USING ERRCODE='check_violation';
    END IF;
 END LOOP;
 RETURN NEW;
END;
$dispatch$;
DROP TRIGGER IF EXISTS trg_order_dispatch_recall ON public.order_queue;
CREATE TRIGGER trg_order_dispatch_recall
 BEFORE INSERT OR UPDATE OF status ON public.order_queue
 FOR EACH ROW EXECUTE FUNCTION public.guard_order_dispatch_recall();
