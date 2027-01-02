import logging
import logging.config

import redis as redis_lib
import sentry_sdk
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager

from app.middleware.module_guard import require_module_enabled
from app.middleware.subscription_guard import require_active_subscription
from app.services.entitlements import require_entitlement
from app.config import get_settings
from app.api import chat, dashboard, accounts, inventory, settings as settings_router, webhooks, actions, auth, agent, notifications, inbox, workflows, feed, setup, computer_use as computer_use_router, billing
from app.api import field_plan, field_sales
from app.api import docs as docs_router
from app.api import briefing as briefing_router
from app.api import finance_workspace as finance_workspace_router
from app.api import finance_ar_preview as finance_ar_preview_router
from app.api import finance_planning as finance_planning_router
from app.api import account_security as account_security_router
from app.api import outlook_oauth as outlook_oauth_router
from app.utils.error_handler import register_error_handlers
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.middleware.request_id import RequestIDMiddleware
from app.middleware.tenant import TenantMiddleware
from app.middleware.finance_role_boundary import FinanceRoleBoundaryMiddleware
from app.middleware.department_role_boundary import DepartmentRoleBoundaryMiddleware
from app.middleware.active_session_boundary import ActiveSessionBoundaryMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.utils.log_safety import configure_safe_transport_logging

settings = get_settings()

# ── Structured JSON logging ────────────────────────────────────────────────────
_LOG_FORMAT = "json" if not settings.debug else "text"

if _LOG_FORMAT == "json":
    try:
        from pythonjsonlogger import jsonlogger

        class _RequestContextFilter(logging.Filter):
            """Injects request_id into every log record if available."""
            def filter(self, record):
                if not hasattr(record, "request_id"):
                    record.request_id = "-"
                return True

        _handler = logging.StreamHandler()
        _handler.setFormatter(
            jsonlogger.JsonFormatter(
                fmt="%(asctime)s %(levelname)s %(name)s %(message)s",
                rename_fields={"asctime": "timestamp", "levelname": "level"},
            )
        )
        _handler.addFilter(_RequestContextFilter())
        logging.root.setLevel(logging.INFO)
        logging.root.handlers = [_handler]
    except ImportError:
        logging.basicConfig(level=logging.INFO)
else:
    logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(name)s: %(message)s")

# Keep token-bearing outbound transport URLs out of Railway's retained logs.
configure_safe_transport_logging()

log = logging.getLogger(__name__)

# ── Sentry ─────────────────────────────────────────────────────────────────────
if settings.sentry_dsn:
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        traces_sample_rate=0.2,
        environment="development" if settings.debug else "production",
        send_default_pii=False,  # never attach cookies, headers, or user IP by default
        before_send=lambda event, hint: _scrub_sentry_event(event),
    )


# Substrings that mark a value as sensitive (case-insensitive) — matched against
# local-variable names and request header/cookie keys.
_SENSITIVE_KEY_MARKERS = (
    "password", "passwd", "secret", "token", "authorization", "auth", "cookie",
    "session", "api_key", "apikey", "key", "credential", "card", "cvv", "ssn",
    "email", "prompt", "screenshot", "otp", "2fa", "totp",
)


def _is_sensitive_key(name: str) -> bool:
    n = str(name).lower()
    return any(marker in n for marker in _SENSITIVE_KEY_MARKERS)


def _redact_mapping(mapping: dict) -> None:
    if not isinstance(mapping, dict):
        return
    for k in list(mapping.keys()):
        if _is_sensitive_key(k):
            mapping[k] = "[redacted]"


def _scrub_sentry_event(event: dict) -> dict:
    """
    Strip sensitive data before sending to Sentry: local vars in every stack
    frame, request headers, cookies, and request body. Fail-closed — if the
    structure is unexpected we still drop the request body.
    """
    try:
        # Scrub local variables in ALL frames of ALL exception values.
        for value in event.get("exception", {}).get("values", []):
            for frame in value.get("stacktrace", {}).get("frames", []):
                _redact_mapping(frame.get("vars", {}))

        # Scrub the request context: headers, cookies, and body.
        request = event.get("request")
        if isinstance(request, dict):
            _redact_mapping(request.get("headers", {}))
            _redact_mapping(request.get("cookies", {}))
            # Never ship request bodies (may contain email/accounting/PII/prompts).
            request.pop("data", None)

        # Never ship user PII beyond an opaque id.
        user = event.get("user")
        if isinstance(user, dict):
            for k in ("email", "ip_address", "username"):
                user.pop(k, None)
    except Exception:
        # If scrubbing itself fails, drop the potentially-sensitive request block.
        if isinstance(event, dict):
            event.pop("request", None)
    return event


# ── Lifespan ───────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("SecretaryAI API starting up")
    current_settings = get_settings()
    if current_settings.secretaryai_enforce_runtime_db_role_audit:
        from app.auth.runtime_role_audit import require_safe_runtime_database_role
        evidence = await require_safe_runtime_database_role(
            database_url=current_settings.database_url,
            expected_project_ref=current_settings.secretaryai_expected_supabase_project_ref.strip(),
        )
        log.info(
            "Runtime database identity audit passed for role=%s",
            evidence.current_role,
        )
    yield
    log.info("SecretaryAI API shut down")


# ── Single source of truth for the release version ─────────────────────────────
# Imported from the package so every artifact/response reports one value.
from app import __version__ as APP_VERSION

# ── Docs & OpenAPI: closed by default in production ────────────────────────────
# In production the raw schema (/openapi.json) and the Swagger UI (/docs) are
# BOTH off unless a valid X-Docs-Key is presented — the schema is not public.
_EXPOSE_OPENAPI = settings.debug

app = FastAPI(
    title="SecretaryAI API",
    version=APP_VERSION,
    description="AI operations manager for importers and distributors",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    # Disable the default public /openapi.json in production; a key-gated route
    # is registered below instead.
    openapi_url="/openapi.json" if _EXPOSE_OPENAPI else None,
)

from fastapi.openapi.docs import get_swagger_ui_html
from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse


def _docs_key_ok(request: Request) -> bool:
    """Accept a header or browser HTTP Basic auth, never a URL query key."""
    import base64
    import binascii
    import hmac

    expected = getattr(settings, "docs_api_key", "") or ""
    if not expected:
        return False

    provided = request.headers.get("x-docs-key", "") or ""
    if not provided:
        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("basic "):
            try:
                raw = base64.b64decode(
                    authorization.split(" ", 1)[1], validate=True
                ).decode("utf-8")
                username, separator, password = raw.partition(":")
                if separator and username == "docs":
                    provided = password
            except (binascii.Error, UnicodeDecodeError, ValueError):
                pass

    # No docs key is ever accepted from, or copied into, a query string.
    return hmac.compare_digest(provided, expected)


def _docs_unauthorized() -> JSONResponse:
    return JSONResponse(
        {"detail": "Not authorized. Supply X-Docs-Key or HTTP Basic auth."},
        status_code=401,
        headers={
            "WWW-Authenticate": 'Basic realm="SecretaryAI Docs"',
            "Cache-Control": "no-store",
        },
    )


if not _EXPOSE_OPENAPI:
    @app.get("/openapi.json", include_in_schema=False)
    async def guarded_openapi(request: Request):
        """Production OpenAPI schema — gated without URL-based credentials."""
        if not _docs_key_ok(request):
            return _docs_unauthorized()
        return JSONResponse(app.openapi(), headers={"Cache-Control": "no-store"})


@app.get("/docs", include_in_schema=False)
async def custom_docs(request: Request):
    """API docs — use X-Docs-Key or browser Basic auth, never a query secret."""
    if not _docs_key_ok(request):
        return _docs_unauthorized()
    # The browser reuses its HTTP Basic credentials for /openapi.json.
    # Do not place DOCS_API_KEY in HTML, schema URLs, or query strings.
    response = get_swagger_ui_html(
        openapi_url="/openapi.json", title="SecretaryAI API"
    )
    response.headers["Cache-Control"] = "no-store"
    return response


# ── Middleware ─────────────────────────────────────────────────────────────────
# Starlette wraps in reverse: the LAST add_middleware call is the OUTERMOST.
# Resulting request order (outer → inner):
#   CORS → SecurityHeaders → RequestID → Timeout → FinanceBoundary → Tenant → RateLimit → ActiveSessionBoundary → routes
# Tenant MUST run before RateLimit so request.state.company_id exists when the
# limiter builds its key — otherwise every tenant shared one "anonymous" bucket
# and a single client could 429 the whole user base.
from app.middleware.timeout import TimeoutMiddleware

# Staging-only live DB/JTI validation runs after rate limiting and before
# legacy route handlers; floods cannot perform an unbounded DB lookup first.
app.add_middleware(ActiveSessionBoundaryMiddleware)
app.add_middleware(RateLimitMiddleware, redis_url=settings.redis_url)
app.add_middleware(TenantMiddleware)
app.add_middleware(FinanceRoleBoundaryMiddleware)
# Warehouse / compliance / accounting staff: same deny-by-default idea.
app.add_middleware(DepartmentRoleBoundaryMiddleware)
# Hard wall-clock guard against hung upstreams (DB/LLM). Generous on purpose:
# it is a hang guard, not a latency budget — long LLM turns must not be cut.
app.add_middleware(TimeoutMiddleware, timeout_seconds=120)
# These wrappers must be OUTSIDE every middleware that can reject a request:
# stale/revoked identities, finance boundaries, rate limits and timeouts must
# retain request correlation and security headers even when routes never run.
app.add_middleware(RequestIDMiddleware)
app.add_middleware(SecurityHeadersMiddleware)

_cors_origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
_allow_all = "*" in _cors_origins

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if _allow_all else _cors_origins,
    allow_credentials=not _allow_all,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-Request-ID"],
)

# ── Routers ────────────────────────────────────────────────────────────────────
#
# The paywall is applied HERE, at the router level, rather than endpoint by
# endpoint. `require_active_subscription` existed but was wired to zero routes,
# so every account got the whole product for nothing. Listing it once per
# router means the paid/free boundary is auditable by reading this block, and a
# newly added endpoint inside a paid router is covered by default — the failure
# mode is "accidentally gated" (a 402 someone reports) rather than
# "accidentally free" (revenue lost silently).
#
# PAID: the product itself.
# FREE, and deliberately so:
#   auth      — you cannot sign up or sign in to pay if signing in is paywalled
#   billing    — the subscribe/checkout routes; gating them locks out the very
#                customer who is trying to start paying
#   setup      — onboarding runs before a subscription exists
#   settings   — an unpaid or lapsed account must still be able to see and
#                change its own configuration, and cancel
#   webhooks   — called by Stripe and Intuit, which hold no user JWT
#   admin      — internal; protected by RBAC, not by subscription
#   docs       — the OpenAPI/ReDoc reference, gated by X-Docs-Key (see
#                app/api/docs.py). It is developer documentation, not a
#                customer feature, and it holds no user session to check.
#
# The grace period (7 days after canceled/past_due) and `trialing` status are
# handled inside the dependency, so a lapsed customer is not cut off instantly.
#
# The gate is tied to BILLING_ENABLED. Gating routes while billing is switched
# off would produce a product nobody can use and nobody can buy: every paid
# route 402s and checkout hands back a mock URL. A production start with
# billing enabled but Stripe unconfigured is refused outright in app/config.py,
# so these two cannot drift apart silently.
# Plan entitlements (app/services/entitlements.py) sit on top of the paywall:
# a paying Starter tenant still gets 403 plan_upgrade_required on modules
# that belong to Professional or Enterprise. Both are off when billing is off.
if settings.billing_enabled:
    _PAID = [Depends(require_active_subscription())]
    # A missing price stops only that plan's checkout, so warn instead of
    # refusing to start.
    from app.services.entitlements import missing_price_settings
    if missing_price_settings():
        log.warning("Billing is on but these settings are missing, so those plans cannot be bought: %s",
                    ", ".join(missing_price_settings()))
else:
    _PAID = []
    log.warning(
        "BILLING_ENABLED is false — the subscription paywall is OFF and every "
        "signup gets the full product for free. This is only correct for an "
        "internal or pilot deployment."
    )

app.include_router(chat.router,             prefix="/api/chat",          tags=["chat"],          dependencies=_PAID)
app.include_router(dashboard.router,        prefix="/api/dashboard",     tags=["dashboard"],     dependencies=_PAID)
app.include_router(briefing_router.router,  prefix="/api/briefing",      tags=["briefing"],      dependencies=_PAID)
app.include_router(finance_workspace_router.router, prefix="/api/finance", tags=["finance-workspace"], dependencies=[*_PAID, Depends(require_entitlement("finance_workspace"))])
app.include_router(finance_ar_preview_router.router, prefix="/api/finance", tags=["finance-ar-acceptance"], dependencies=_PAID)
app.include_router(finance_planning_router.router, prefix="/api/finance/planning", tags=["finance-planning"], dependencies=[*_PAID, Depends(require_entitlement("finance_workspace"))])
from app.api import home_figures as home_figures_router  # noqa: E402
app.include_router(home_figures_router.router, prefix="/api/home", tags=["home"], dependencies=_PAID)
app.include_router(accounts.router,         prefix="/api/accounts",      tags=["accounts"],      dependencies=_PAID)
app.include_router(field_sales.router, prefix="/api/field", tags=["accounts"], dependencies=_PAID)
app.include_router(field_plan.router, prefix="/api/field", tags=["accounts"], dependencies=_PAID)
app.include_router(inventory.router,        prefix="/api/inventory",     tags=["inventory"],     dependencies=_PAID)
from app.api import google_sheets as google_sheets_router
app.include_router(google_sheets_router.router, prefix="/api/google-sheets", tags=["google-sheets"], dependencies=_PAID)
app.include_router(actions.router,          prefix="/api/actions",       tags=["actions"],       dependencies=_PAID)
app.include_router(agent.router,            prefix="/api/agent",         tags=["agent"],         dependencies=_PAID)
app.include_router(notifications.router,    prefix="/api/notifications", tags=["notifications"], dependencies=_PAID)
app.include_router(inbox.router,            prefix="/api/inbox",         tags=["inbox"],         dependencies=_PAID)
from app.api import communications as communications_router  # noqa: E402
app.include_router(communications_router.router, prefix="/api/communications", tags=["communications"], dependencies=_PAID)
from app.api import meet as meet_router  # noqa: E402
app.include_router(meet_router.router, prefix="/api/meet", tags=["meet"], dependencies=_PAID)
app.include_router(workflows.router,        prefix="/api/workflows",     tags=["workflows"],     dependencies=[*_PAID, Depends(require_entitlement("workflow_automation"))])
app.include_router(feed.router,             prefix="/api/feed",          tags=["feed"],          dependencies=_PAID)
from app.api import alert_actions as alert_actions_router
app.include_router(alert_actions_router.router, prefix="/api/alerts", tags=["lola-alerts"], dependencies=_PAID)
app.include_router(
    computer_use_router.router,
    prefix="/api/computer-use",
    tags=["computer-use"],
    dependencies=[*_PAID, Depends(require_module_enabled("computer_use_enabled", "Computer Use")), Depends(require_entitlement("computer_use"))],
)

# Free — see the note above for why each one is not gated.
app.include_router(settings_router.router,  prefix="/api/settings",      tags=["settings"])
app.include_router(webhooks.router,         prefix="/webhooks",          tags=["webhooks"])
app.include_router(auth.router,             prefix="/auth",              tags=["auth"])
app.include_router(outlook_oauth_router.router, prefix="/auth/outlook", tags=["auth"])
app.include_router(account_security_router.router, prefix="/auth",          tags=["account-security"])
app.include_router(setup.router,            prefix="/api/setup",         tags=["setup"])
app.include_router(billing.router,          prefix="/api/billing",       tags=["billing"])

from app.api import logistics as logistics_router
app.include_router(
    logistics_router.router,
    prefix="/api/logistics",
    tags=["logistics"],
    dependencies=[*_PAID, Depends(require_module_enabled("logistics_enabled", "Logistics")), Depends(require_entitlement("logistics_pipeline"))],
)
from app.api import customs_portal as customs_portal_router
app.include_router(
    customs_portal_router.router,
    prefix="/api/logistics/customs-portal",
    tags=["logistics"],
    dependencies=[*_PAID, Depends(require_module_enabled("logistics_enabled", "Logistics")), Depends(require_entitlement("logistics_pipeline"))],
)
from app.api import compliance as compliance_router
app.include_router(
    compliance_router.router,
    prefix="/api/compliance",
    tags=["compliance"],
    dependencies=[*_PAID, Depends(require_module_enabled("compliance_enabled", "Compliance")), Depends(require_entitlement("compliance"))],
)
from app.api import sales_ops as sales_ops_router
app.include_router(sales_ops_router.router,    prefix="/api/sales-ops",      dependencies=_PAID)
from app.api import compliance_department as compliance_department_router
app.include_router(
    compliance_department_router.router,
    prefix="/api/compliance/department",
    tags=["compliance-department"],
    dependencies=[*_PAID, Depends(require_module_enabled("compliance_enabled", "Compliance")), Depends(require_entitlement("compliance"))],
)
from app.api import compliance_desk as compliance_desk_router
app.include_router(
    compliance_desk_router.router,
    prefix="/api/compliance/department",
    tags=["compliance-department"],
    dependencies=[*_PAID, Depends(require_module_enabled("compliance_enabled", "Compliance")), Depends(require_entitlement("compliance"))],
)
from app.api import report_studio as report_studio_router
app.include_router(report_studio_router.router, prefix="/api/report-studio", tags=["report-studio"], dependencies=_PAID)
from app.api import insights as insights_router
app.include_router(insights_router.router,     prefix="/api/insights",       tags=["insights"],   dependencies=_PAID)
# connectors is NOT gated at the router level: /heartbeat, /tasks, /task-result,
# /sync-status and /error authenticate with a *connector* token via
# get_connector_identity, not a user JWT. A router-wide user-subscription check
# would reject the agent with a 401 it can do nothing about. Its user-facing
# endpoints carry the dependency individually — see app/api/connectors.py.
from app.api import connectors as connectors_router
app.include_router(connectors_router.router,   prefix="/api/connectors",     tags=["connectors"])
from app.api import company_connections as company_connections_router
app.include_router(company_connections_router.router, prefix="/api/company-connections", tags=["company-connections"], dependencies=_PAID)
app.include_router(docs_router.router,         prefix="/api/docs",           tags=["docs"])
from app.api import admin as admin_router
app.include_router(admin_router.router,        prefix="/api/admin",          tags=["admin"])
from app.api import team as team_router
from app.api import company_setup as company_setup_router
app.include_router(company_setup_router.router, prefix="/api/company-setup", tags=["company-setup"], dependencies=_PAID)
from app.api import pick as pick_router
app.include_router(pick_router.router, prefix="/api/pick", tags=["pick"], dependencies=_PAID)
app.include_router(team_router.router,          prefix="/api/team",           tags=["team"])
# Safety controls are deliberately NOT paywalled: an owner must always be able
# to stop automation, even with a lapsed subscription.
from app.api import safety as safety_router
from app.api import pricing_desk as pricing_desk_router
from app.api import rate_changes as rate_changes_router
app.include_router(pricing_desk_router.router,  prefix="/api/pricing-desk",   tags=["pricing-desk"],  dependencies=_PAID)
app.include_router(rate_changes_router.router,  prefix="/api/rate-changes",   tags=["rate-changes"],  dependencies=_PAID)
app.include_router(safety_router.router,        prefix="/api/safety",         tags=["safety"])
from app.api import feature_builder as feature_builder_router
from app.api import bill_backs as bill_backs_router
app.include_router(bill_backs_router.router,    prefix="/api/bill-backs",     tags=["bill-backs"],    dependencies=_PAID)
from app.api import supplier_orders as supplier_orders_router
app.include_router(supplier_orders_router.router, prefix="/api/supplier-orders", tags=["supplier-orders"], dependencies=_PAID)
app.include_router(feature_builder_router.router, prefix="/api/feature-builder", tags=["feature-builder"], dependencies=_PAID)
from app.api import workspace as workspace_router
app.include_router(workspace_router.router,     prefix="/api/workspace",      tags=["workspace"], dependencies=_PAID)
from app.api import leadership as leadership_router
app.include_router(leadership_router.router,    prefix="/api/leadership",     tags=["leadership"], dependencies=_PAID)
from app.api import team_link as team_link_router
app.include_router(team_link_router.router,     prefix="/api/team-link",      tags=["team-link"],  dependencies=_PAID)
# Alert channels: per-user settings are free like /api/settings (a lapsed
# account must still be able to opt out); provider webhooks hold no user JWT
# and authenticate by provider signature.
from app.api import alert_channels as alert_channels_router
from app.api import alert_webhooks as alert_webhooks_router
app.include_router(alert_channels_router.router, prefix="/api/alert-channels", tags=["alert-channels"])
app.include_router(alert_webhooks_router.router, prefix="/webhooks/alerts",   tags=["webhooks"])

register_error_handlers(app)


# ── Health check — deep ping ──────────────────────────────────────────────────
@app.get("/health", tags=["ops"])
async def health_check():
    """
    Readiness probe — returns 200 only if DB and Redis are reachable.
    Kubernetes / Docker health checks should hit this endpoint.
    """
    checks: dict[str, str] = {}
    ok = True

    # Redis
    try:
        r = redis_lib.from_url(settings.redis_url, socket_connect_timeout=1)
        r.ping()
        checks["redis"] = "ok"
    except Exception as exc:
        # Log the detail server-side only; never leak host/DSN/exception text.
        log.error("health: redis check failed: %s", exc)
        checks["redis"] = "error"
        ok = False

    # Supabase (lightweight table count query)
    try:
        from supabase import create_client
        db = create_client(settings.supabase_url, settings.supabase_service_role_key)
        db.table("companies").select("id", count="exact").limit(1).execute()
        checks["db"] = "ok"
    except Exception as exc:
        log.error("health: db check failed: %s", exc)
        checks["db"] = "error"
        ok = False

    status_code = 200 if ok else 503
    return JSONResponse(
        {"status": "ok" if ok else "degraded", "version": APP_VERSION, "checks": checks},
        status_code=status_code,
    )
