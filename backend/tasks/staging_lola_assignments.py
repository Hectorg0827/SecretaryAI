"""Run only Lola's assignment checks for the allowlisted staging sandbox."""
import asyncio
import os
from urllib.parse import urlparse

from app.config import get_settings
from app.leadership.assignments import run_due
from app.middleware.subscription_guard import companies_with_access
from app.utils.log_safety import configure_safe_transport_logging
from tasks.base import build_adapter, get_supabase, task_lock
from tasks.staging_snapshot_job import validated_company_id, STAGING_SUPABASE_REF


def run_once(*, settings=None, environ=None):
    cfg = settings or get_settings()
    env = os.environ if environ is None else environ
    company_id = validated_company_id(cfg, env)
    url = urlparse(str(cfg.supabase_url))
    if (url.scheme != "https" or url.hostname != f"{STAGING_SUPABASE_REF}.supabase.co"
            or env.get("LOLA_STAGING_ASSIGNMENTS") != "enabled"):
        raise RuntimeError("Lola sandbox configuration is not enabled")
    with task_lock("lola_assignments", ttl_seconds=1800) as acquired:
        if not acquired:
            return "busy"
        db = get_supabase()
        rows = (db.table("companies").select("*").eq("id", company_id)
                .eq("qb_connection_status", "connected").limit(2).execute().data or [])
        if (len(rows) != 1 or rows[0].get("id") != company_id or rows[0].get("qb_type") != "online"
                or not companies_with_access(db, rows)):
            raise RuntimeError("Pilot sandbox unavailable")
        # Keep email and unrelated connector credentials out of the adapter.
        company = {k: v for k, v in rows[0].items()
                   if k in ("id", "qb_type", "qb_connection_status", "inventory_quantity_policy")
                   or k.startswith("qbo_")}
        company["_qbo_only"] = True
        checked = asyncio.run(run_due(db, company, build_adapter))
        return f"checked={checked}"


if __name__ == "__main__":
    configure_safe_transport_logging()
    try:
        print(run_once())
    except Exception:
        raise SystemExit("Staging assignment sweep failed") from None
