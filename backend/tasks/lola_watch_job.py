"""Single-company cron for the isolated Lola pilot. No general Beat scheduler."""
import json
import os
import sys
from uuid import UUID


def validate(cfg, environ):
    from app.proactive.service import enabled

    if (not enabled(cfg) or environ.get("RAILWAY_ENVIRONMENT_NAME", "staging") != "staging"
            or cfg.intuit_environment != "sandbox" or cfg.computer_use_enabled
            or cfg.secretaryai_push_delivery_enabled or cfg.secretaryai_invite_delivery_enabled
            or cfg.secretaryai_email_delivery_mode != "disabled"
            or cfg.secretaryai_live_email_delivery_approved or cfg.secretaryai_staging_email_pilot_enabled):
        raise ValueError("Unsafe environment")
    if str(UUID(cfg.lola_watch_company_id)) != cfg.lola_watch_company_id:
        raise ValueError("Pilot company required")


def run_once(cfg, environ, run):
    validate(cfg, environ)
    result = run()
    if result == {"skipped": True}:
        return {"skipped": True}
    keys = ("checked", "stopped", "unavailable")
    if not isinstance(result, dict) or not all(type(result.get(k)) is int and result[k] >= 0 for k in keys):
        raise ValueError("Unconfirmed run")
    return {k: result[k] for k in keys}


def main():
    try:
        from app.config import get_settings
        from app.utils.log_safety import configure_safe_transport_logging

        configure_safe_transport_logging()
        cfg = get_settings()
        from tasks.lola_watches import check_due

        # Direct invocation retains the Redis lock and the scheduled-task
        # permission checks. No unrelated worker consumes a broker message.
        outcome = run_once(cfg, os.environ, check_due.run)
    except Exception:
        print("Lola watch check failed. Verify pilot configuration and service health.", file=sys.stderr)
        return 1
    print(json.dumps(outcome, sort_keys=True))
    return 1 if outcome.get("unavailable", 0) else 0


if __name__ == "__main__":
    import signal

    # Linux cron has no Celery hard time limit. Stop before the 280s lock TTL.
    signal.alarm(250)
    raise SystemExit(main())
