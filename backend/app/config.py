from pydantic_settings import BaseSettings
from pydantic import model_validator
from decimal import Decimal
from functools import lru_cache
from urllib.parse import urlsplit
import re

# Non-production Supabase project refs (shared staging parent + disposable branches)
# that must never be accepted when SECRETARYAI_DEPLOYMENT_ENV=production enables
# restricted least-privilege database credentials.
_NON_PRODUCTION_SUPABASE_REFS = frozenset({
    "xerktvdgjvjozvckjyfp",
    "gpeytsazslopipmplixe",
    "toujmmvlgktprabjbccq",
    "djfcginvavwuyfxxlyjv",
    "keopiqwmcrftydjvztev",
    "ontqkqgofkghsdgtqwsm",
})


class Settings(BaseSettings):
    # App
    app_name: str = "SecretaryAI"
    debug: bool = False
    secret_key: str
    # AES-GCM key for persisted credentials; accepts legacy SECRET_KEY ciphertext
    # during staged rollout. Use a distinct, random value (not a password).
    encryption_key: str = ""
    encryption_key_previous: str = ""

    # Supabase
    supabase_url: str
    supabase_anon_key: str
    supabase_service_role_key: str
    database_url: str

    # Opt-in for the restricted registration identity (staging or dedicated production).
    # No ordinary DATABASE_URL fallback when enabled; requires the private
    # secretary_internal.register_owner_atomic RPC and scoped secretary_registrar login.
    secretaryai_restricted_registrar_enabled: bool = False
    secretaryai_registrar_database_url: str = ""
    # Opt-in fail-closed startup gate verifying DATABASE_URL authenticates as the
    # least-privilege secretary_runtime role without BYPASSRLS, superuser,
    # ownership, or destructive privileges on companies / logistics_events.
    secretaryai_enforce_runtime_db_role_audit: bool = False

    # A separately deployed staging stack must name its Supabase project
    # explicitly. These values are not secrets; never reuse Lyo or production.
    secretaryai_deployment_env: str = ""
    secretaryai_expected_supabase_project_ref: str = ""
    # Disabled until explicitly enabled on an isolated staging deployment;
    # the AR preview performs only authorized read-side sandbox comparisons.
    secretaryai_ar_payment_preview_enabled: bool = False
    # Report-only acceptance mode; never set on the shared or live app.
    secretaryai_report_only_acceptance_enabled: bool = False
    # Comma-separated canonical tenant UUIDs, isolated staging only.
    secretaryai_report_cutover_company_ids: str = ""
    # Explicit opt-in; staging acceptance must not contact customer devices.
    secretaryai_push_delivery_enabled: bool = False
    secretaryai_email_delivery_mode: str = "disabled"
    secretaryai_live_email_delivery_approved: bool = False
    secretaryai_staging_email_pilot_enabled: bool = False
    # Separate, explicitly recipient-scoped identity onboarding email only.
    # This does not enable any business/customer email flows in staging.
    secretaryai_invite_delivery_enabled: bool = False
    secretaryai_invite_email_recipient: str = ""

    # Anthropic / Claude
    anthropic_api_key: str
    # claude_model pins the Sonnet-tier version. Haiku tier is always pinned to
    # claude-haiku-4-5-20251001 via model_router.py and is not overridable here
    # (prevents accidental cost blowout from operator misconfiguration).
    claude_model: str = "claude-sonnet-4-6"
    # AI cost tracking and the monthly spending limit (app/ai/usage.py).
    ai_usage_tracking_enabled: bool = True
    # Per company, per calendar month (UTC), in US dollars. 0 = no limit. A row
    # in ai_spending_limits overrides it for one company.
    ai_monthly_limit_usd: Decimal = Decimal("175")
    # Comma-separated company ids whose owner also sees AI cost in dollars.
    # Everyone else sees only the share of the allowance used.
    ai_cost_visible_company_ids: str = ""

    # Conductor (QB Desktop)
    conductor_api_key: str = ""
    # Conductor's publishable key (pk_...). Its sign-in page needs both keys.
    conductor_publishable_key: str = ""
    # Never reuse the operator's Conductor API key to authenticate inbound webhooks.
    conductor_webhook_secret: str = ""
    # The separately installed local QuickBooks Desktop connector (connector/).
    # OFF by default: the connector program needs the operator's Conductor API
    # key on the machine it runs on, and that key reaches every company's
    # QuickBooks Desktop, so it must never be installed on a customer's
    # computer. Turn on only for an operator-run connector.
    local_connector_enabled: bool = False

    # Intuit / QuickBooks Online
    intuit_client_id: str = ""
    intuit_client_secret: str = ""
    intuit_redirect_uri: str = ""
    intuit_environment: str = "production"  # or "sandbox"
    # Webhook verifier token from the Intuit developer portal; QBO webhooks are
    # rejected (fail-closed) until this is set.
    intuit_webhook_verifier_token: str = ""

    # Optional local ClamAV daemon socket for private evidence scanning.
    # Blank means scanning fails closed; never use public TCP clamd.
    clamav_unix_socket: str = ""

    # Redis / Celery
    redis_url: str = "redis://localhost:6379/0"

    # SendGrid
    sendgrid_api_key: str = ""
    resend_api_key: str = ""
    resed_api_key: str = ""  # Legacy misspelling on isolated staging service.
    from_email: str = "secretary@secretaryai.com"
    # Optional comma-separated domain allow-list for auto-sent (NOTIFY) alert
    # emails. When set, alerts may only go to these domains. Empty = no restriction.
    alert_email_allowlist: str = ""

    # Security
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 7
    api_key_rotation_hours: int = 24

    # Google APIs (Gmail + Sheets)
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""

    # Microsoft Graph delegated mailbox OAuth (staging-only onboarding).
    ms_client_id: str = ""
    ms_client_secret: str = ""
    ms_redirect_uri: str = ""
    ms_tenant: str = "common"

    # v1 module switches — off by default until module-specific launch gates pass
    logistics_enabled: bool = False
    compliance_enabled: bool = False
    # Pricing desk: let companies that switch it on send product names, codes and
    # approved prices to QuickBooks. Off until proven on a practice company.
    quickbooks_product_sync_enabled: bool = False
    # Pricing desk: monthly review of tax, tariff and fee pages (reads public
    # .gov pages only). The review is recorded in the app for each company.
    rate_review_enabled: bool = True
    # Finance: create AR collection-reminder DRAFTS in the approval queue.
    # Off by default. Drafts are never sent automatically.
    finance_collection_reminder_drafts_enabled: bool = False

    # Ocean container tracking (Logistics v1.1). Off by default; also requires
    # logistics_enabled. Keys come only from the environment, never the client.
    vessel_tracking_enabled: bool = False
    vessel_tracking_provider: str = "terminal49"   # terminal49 | vizion
    terminal49_api_key: str = ""
    vizion_api_key: str = ""

    # Computer Use safety (off by default in v1; see issue #53)
    computer_use_enabled: bool = False
    # Background research for owner watch items (reads public RSS/Atom feeds
    # the owner configured). Off by default; findings stay unverified until a
    # person confirms them.
    research_watch_enabled: bool = False
    computer_use_max_steps: int = 50
    computer_use_screenshot_width: int = 1280
    computer_use_screenshot_height: int = 720

    # CORS — comma-separated list of allowed origins
    # Set to "*" to allow all (useful for mobile/dev). In production list explicit origins.
    cors_origins: str = "http://localhost:5173,https://app.secretaryai.com,http://localhost:8081,http://localhost:19006"

    # OpenAI (optional — used for Whisper speech-to-text transcription)
    openai_api_key: str = ""
    # OpenAI also answers for Lola when Claude fails (app/ai/switchboard.py).
    ai_backup_enabled: bool = True
    # Claude's discount for instructions that repeat between questions.
    ai_prompt_cache_enabled: bool = True
    ai_backup_small_model: str = "gpt-6-luna"
    ai_backup_strong_model: str = "gpt-6.2-sol"
    # Practice run: send everything the backup can do to OpenAI. Leave off.
    ai_backup_drill: bool = False

    # Industry Module — controls which intelligence module is loaded
    default_industry_module: str = "wholesale_distribution"

    # Frontend base URL — used for OAuth redirect responses (QBO callback)
    frontend_url: str = ""

    # Stripe
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_publishable_key: str = ""

    # Billing master switch.
    #
    # When true (the default) the paid routers in app/main.py are gated behind
    # require_active_subscription, and a production start REFUSES unless Stripe
    # is configured — see the validator below. The two have to move together:
    # a paywalled deployment with no Stripe is a product nobody can use and
    # nobody can buy, because every route returns 402 and checkout hands back a
    # mock URL.
    #
    # Set it to false only for an internal or pilot deployment that is
    # deliberately free. The app then logs, loudly and on every start, that it
    # is serving the whole product for nothing.
    billing_enabled: bool = True

    # Sentry
    sentry_dsn: str = ""

    # API docs — set to a secret string to expose /docs in production behind X-Docs-Key header
    # Leave empty to disable /docs entirely in production (docs still available in debug mode)
    docs_api_key: str = ""

    # Alert delivery channels (app/alert_delivery). Internal alerts to the
    # company's own users only. Every outside channel is OFF by default; all
    # provider keys come from the environment only.
    email_alerts_enabled: bool = False
    sms_alerts_enabled: bool = False
    whatsapp_alerts_enabled: bool = False
    whatsapp_alert_provider: str = "twilio"  # "twilio" or "meta"
    telegram_alerts_enabled: bool = False
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_sms_from: str = ""          # E.164 sender number
    twilio_whatsapp_from: str = ""     # E.164 WhatsApp Business sender
    # Approved Twilio Content template SIDs (HX...). WhatsApp alerts and codes
    # are only sent through these; blank means WhatsApp-via-Twilio stays off.
    twilio_whatsapp_alert_content_sid: str = ""   # variables {{1}} title, {{2}} details
    twilio_whatsapp_code_content_sid: str = ""    # variable {{1}} the 6-digit code
    meta_whatsapp_access_token: str = ""
    meta_whatsapp_phone_number_id: str = ""
    meta_whatsapp_app_secret: str = ""
    meta_whatsapp_verify_token: str = ""
    meta_whatsapp_alert_template: str = ""   # Meta-approved template name
    meta_whatsapp_code_template: str = ""    # Meta-approved authentication template
    meta_whatsapp_graph_version: str = "v21.0"
    telegram_bot_token: str = ""
    telegram_bot_username: str = ""
    telegram_webhook_secret: str = ""
    # Public base URL the providers call (Twilio signs the exact URL).
    alert_webhook_base_url: str = ""
    alert_user_channel_max_per_hour: int = 10
    alert_company_text_max_per_hour: int = 200

    class Config:
        env_file = ".env"
        case_sensitive = False
        # An operator-added key that this model doesn't know about (a typo, or a
        # var meant for another service) must not crash the API at startup.
        extra = "ignore"

    @model_validator(mode="after")
    def _validate(self) -> "Settings":
        errors: list[str] = []

        # Secret key must be strong enough to be used as an AES-256 key seed
        if len(self.secret_key) < 32:
            errors.append(
                f"SECRET_KEY must be at least 32 characters (got {len(self.secret_key)}). "
                "Generate one with: python -c \"import secrets; print(secrets.token_hex(32))\""
            )

        if self.encryption_key and len(self.encryption_key) < 32:
            errors.append("ENCRYPTION_KEY must be at least 32 characters")
        if self.encryption_key and self.encryption_key == self.secret_key:
            errors.append("ENCRYPTION_KEY must be different from SECRET_KEY")
        if self.encryption_key_previous and not self.encryption_key:
            errors.append("ENCRYPTION_KEY_PREVIOUS requires ENCRYPTION_KEY")

        from app.reporting.cutover import parse_company_ids
        try:
            cutover_companies = parse_company_ids(self.secretaryai_report_cutover_company_ids)
        except ValueError:
            errors.append("Invalid REPORT_CUTOVER_COMPANY_IDS: canonical UUIDs required")
            cutover_companies = frozenset()
        if self.secretaryai_report_only_acceptance_enabled or cutover_companies:
            ref = self.secretaryai_expected_supabase_project_ref.strip()
            # Isolated reporting tests must reject the live project even if
            # the caller labels all three matching connection settings staging.
            forbidden = _NON_PRODUCTION_SUPABASE_REFS | {"fbozcejrrfgnufstadli"}
            if (self.secretaryai_deployment_env.strip().lower() != "staging"
                    or self.intuit_environment != "sandbox" or not re.fullmatch(r"[a-z0-9]{20}", ref)
                    or ref in forbidden or self.secretaryai_invite_delivery_enabled
                    or self.secretaryai_push_delivery_enabled or urlsplit(self.supabase_url).scheme != "https"
                    or urlsplit(self.supabase_url).hostname != f"{ref}.supabase.co"):
                errors.append("Report-only acceptance requires an isolated staging Supabase project and QuickBooks sandbox")

        if cutover_companies and (self.secretaryai_email_delivery_mode.strip().lower() != "disabled"
                or self.secretaryai_live_email_delivery_approved or self.secretaryai_staging_email_pilot_enabled):
            errors.append("Report tenant cutover requires outbound email disabled")

        if self.secretaryai_restricted_registrar_enabled:
            deploy_env = self.secretaryai_deployment_env.strip().lower()
            expected_ref = self.secretaryai_expected_supabase_project_ref.strip()
            if deploy_env not in ("staging", "production"):
                errors.append(
                    "Restricted registrar requires SECRETARYAI_DEPLOYMENT_ENV set to staging or production"
                )
            elif not re.fullmatch(r"[a-z0-9]{20}", expected_ref):
                errors.append("Restricted registrar credentials or project invalid")
            elif deploy_env == "production" and expected_ref in _NON_PRODUCTION_SUPABASE_REFS:
                errors.append(
                    "Restricted registrar in production refuses staging or preview Supabase projects"
                )
            elif deploy_env == "production" and (
                urlsplit(self.supabase_url).scheme != "https"
                or urlsplit(self.supabase_url).hostname != f"{expected_ref}.supabase.co"
            ):
                errors.append("Restricted registrar production SUPABASE_URL mismatch")
            else:
                try:
                    from app.auth.registrar_rpc import validate_registrar_dsn
                    validate_registrar_dsn(
                        self.secretaryai_registrar_database_url,
                        expected_project_ref=expected_ref,
                    )
                except (ValueError, RuntimeError):
                    # Do not echo credentials, URLs or passwords in errors.
                    errors.append("Restricted registrar credentials or project invalid")

        # Restricted sign-up exists to keep production off privileged logins, so
        # production must also prove DATABASE_URL is secretary_runtime at startup.
        if (self.secretaryai_restricted_registrar_enabled
                and self.secretaryai_deployment_env.strip().lower() == "production"
                and not self.secretaryai_enforce_runtime_db_role_audit):
            errors.append(
                "Restricted registrar in production requires "
                "SECRETARYAI_ENFORCE_RUNTIME_DB_ROLE_AUDIT=true"
            )

        if self.secretaryai_enforce_runtime_db_role_audit:
            try:
                from app.auth.runtime_role_audit import validate_runtime_dsn_scope
                validate_runtime_dsn_scope(
                    self.database_url,
                    expected_project_ref=self.secretaryai_expected_supabase_project_ref.strip(),
                )
            except (ValueError, RuntimeError):
                # Never echo credentials, URLs, or passwords in validation errors.
                errors.append(
                    "Runtime database identity audit requires a scoped secretary_runtime DATABASE_URL"
                )

        # Staging is an isolated control plane: reject cross-project credentials
        # before any database connection, email call or worker startup. Supabase
        # direct URLs have the project ref in the hostname; pooler URLs encode
        # it in the username (postgres.<project-ref> or secretary_runtime.<project-ref>).
        if self.secretaryai_deployment_env.strip().lower() == "staging":
            ref = self.secretaryai_expected_supabase_project_ref.strip()
            if not re.fullmatch(r"[a-z0-9]{20}", ref):
                errors.append(
                    "Staging requires SECRETARYAI_EXPECTED_SUPABASE_PROJECT_REF "
                    "set to the isolated Supabase project's 20-character ref."
                )
            else:
                try:
                    api = urlsplit(self.supabase_url)
                    if api.scheme != "https" or api.hostname != f"{ref}.supabase.co":
                        errors.append(
                            "SUPABASE_URL does not match the expected staging project."
                        )
                except ValueError:
                    errors.append("SUPABASE_URL is invalid for isolated staging.")

                try:
                    db = urlsplit(self.database_url)
                    db_host = db.hostname or ""
                    db_user = db.username or ""
                    matches_direct = db_host == f"db.{ref}.supabase.co"
                    matches_pooler = (
                        db_host.endswith(".pooler.supabase.com")
                        and db_user in (f"postgres.{ref}", f"secretary_runtime.{ref}")
                    )
                    if (db.scheme not in ("postgresql", "postgres")
                            or not (matches_direct or matches_pooler)):
                        errors.append(
                            "DATABASE_URL does not target the expected isolated "
                            "staging Supabase PostgreSQL project."
                        )
                except ValueError:
                    errors.append("DATABASE_URL is invalid for isolated staging.")

            if self.intuit_environment != "sandbox":
                errors.append("Staging requires INTUIT_ENVIRONMENT=sandbox.")
            if self.computer_use_enabled:
                errors.append("Staging requires COMPUTER_USE_ENABLED=false.")
            if (self.secretaryai_email_delivery_mode.strip().lower() != "disabled"
                or self.secretaryai_live_email_delivery_approved
                or self.secretaryai_staging_email_pilot_enabled):
                errors.append(
                    "Staging API requires email delivery and pilot workers disabled. "
                    "Pilot execution must use the separate controlled release procedure."
                )
            if self.secretaryai_invite_delivery_enabled and not re.fullmatch(
                r"[^@\s]+@[^@\s]+\.[^@\s]+",
                self.secretaryai_invite_email_recipient.strip().lower(),
            ):
                errors.append("Staging invitation delivery requires one exact email recipient")
            # Even in deliberately free staging, a stray live key must never
            # become usable by an exposed checkout endpoint.
            if self.stripe_secret_key and not self.stripe_secret_key.startswith("sk_test_"):
                errors.append("Staging billing requires a Stripe test-mode secret key.")

        # If QBO integration is partially configured, require all three fields
        qbo_fields = {
            "INTUIT_CLIENT_ID": self.intuit_client_id,
            "INTUIT_CLIENT_SECRET": self.intuit_client_secret,
            "INTUIT_REDIRECT_URI": self.intuit_redirect_uri,
        }
        qbo_set = {k for k, v in qbo_fields.items() if v}
        if qbo_set and len(qbo_set) != len(qbo_fields):
            missing = sorted(set(qbo_fields) - qbo_set)
            errors.append(
                f"Partial QBO config: {missing} must also be set when using QuickBooks Online"
            )

        # Same for Google OAuth
        google_fields = {
            "GOOGLE_CLIENT_ID": self.google_client_id,
            "GOOGLE_CLIENT_SECRET": self.google_client_secret,
            "GOOGLE_REDIRECT_URI": self.google_redirect_uri,
        }
        google_set = {k for k, v in google_fields.items() if v}
        if google_set and len(google_set) != len(google_fields):
            missing = sorted(set(google_fields) - google_set)
            errors.append(
                f"Partial Google config: {missing} must also be set when using Gmail/Sheets"
            )

        ms_fields = {
            "MS_CLIENT_ID": self.ms_client_id,
            "MS_CLIENT_SECRET": self.ms_client_secret,
            "MS_REDIRECT_URI": self.ms_redirect_uri,
        }
        ms_set = {k for k, v in ms_fields.items() if v}
        if ms_set and len(ms_set) != len(ms_fields):
            errors.append(f"Partial Microsoft config: {sorted(set(ms_fields) - ms_set)}")
        if ms_set and self.secretaryai_deployment_env.strip().lower() == "staging":
            try:
                target = urlsplit(self.ms_redirect_uri)
                if (target.scheme != "https" or target.hostname != "secretaryai-backend-staging.up.railway.app"
                        or target.path != "/auth/outlook/callback" or target.port is not None
                        or target.username or target.password or target.query or target.fragment):
                    errors.append("MS_REDIRECT_URI must be the exact isolated staging callback")
            except ValueError:
                errors.append("MS_REDIRECT_URI is invalid")
        if ms_set and not re.fullmatch(r"common|organizations|consumers|[0-9a-fA-F-]{36}", self.ms_tenant):
            errors.append("MS_TENANT must be common, organizations, consumers, or a tenant UUID")

        # Billing must not be half-configured in production.
        #
        # Before this check, app/api/billing.py fell back to MOCK mode whenever
        # STRIPE_SECRET_KEY was absent: /billing/checkout returned
        # https://mock-stripe.example.com/... and webhooks were ignored. In
        # production that is indistinguishable from working software until
        # someone notices no money has arrived. With the paywall now live, it is
        # worse — every paid route answers 402 and there is no way to pay.
        #
        # So: fail at startup, where it is unmissable, rather than at the first
        # customer's checkout.
        if self.billing_enabled and not self.debug:
            if not self.stripe_secret_key:
                errors.append(
                    "BILLING_ENABLED is true and DEBUG is false, but "
                    "STRIPE_SECRET_KEY is not set. Billing would silently run in "
                    "mock mode: checkout would return a fake URL and no customer "
                    "could pay, while every paid route returns 402. Set "
                    "STRIPE_SECRET_KEY (Stripe Dashboard > Developers > API keys), "
                    "or set BILLING_ENABLED=false to run deliberately free."
                )
            if not self.stripe_webhook_secret:
                errors.append(
                    "BILLING_ENABLED is true and DEBUG is false, but "
                    "STRIPE_WEBHOOK_SECRET is not set. Stripe webhooks would be "
                    "rejected, so subscriptions would never activate, renew or "
                    "cancel in this database and paying customers would still be "
                    "refused. Set STRIPE_WEBHOOK_SECRET (Stripe Dashboard > "
                    "Developers > Webhooks > your endpoint > Signing secret), or "
                    "set BILLING_ENABLED=false to run deliberately free."
                )

        if errors:
            raise ValueError("Configuration errors:\n" + "\n".join(f"  • {e}" for e in errors))

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
