"""Pricing tiers and plan -> feature entitlements.

This module is the single application-side source of truth for what each
plan includes. The latest pricing seed,
``backend/supabase/migrations/20261222160000_pricing_update_2026_12_22.sql``,
mirrors it, and ``tests/test_pricing_entitlements.py`` fails if they drift.

Money is held as integer US cents. Stripe price IDs never live here or in a
migration: they come from deployment configuration
(``STRIPE_PRICE_<PLAN>_<MONTHLY|YEARLY>``), see :func:`configured_price_id`.

Enforcement (:func:`require_entitlement`) follows the same rules as the
subscription paywall:

* ``BILLING_ENABLED=false`` (internal or free pilot) -> everything allowed.
* The company's plan comes only from ``company_subscriptions`` read with the
  service role for the token's ``company_id`` - never from the request.
* An unknown plan id fails closed (403), it does not fall back to a tier.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, HTTPException, Request

from app.api.deps import get_db
from app.auth.rbac import get_current_user
from app.config import get_settings

log = logging.getLogger(__name__)

# ── Feature keys ──────────────────────────────────────────────────────────────
# Plain-language labels are shown in the Settings billing page.
FEATURE_LABELS: dict[str, str] = {
    "qb_sync": "QuickBooks sync",
    "ai_chat": "Lola AI chat",
    "dashboard": "Dashboard",
    "morning_briefing": "Morning briefing",
    "inventory_alerts": "Inventory alerts",
    "insights_reports": "Sales insights",
    "email_inbox": "Email inbox",
    "logistics_pipeline": "Full logistics pipeline",
    "purchasing": "Purchasing and receiving",
    "proactive_intelligence": "Proactive intelligence",
    "workflow_automation": "Workflow automation",
    "qb_desktop": "QuickBooks Desktop helper",
    "finance_workspace": "Finance workspace",
    "compliance": "Compliance and price posting",
    "multi_location": "Multi-location",
    "api_access": "API access",
    "computer_use": "Computer use",
    "whatsapp": "WhatsApp",
    "dedicated_support": "Dedicated support",
}

# 2026-12-22: QuickBooks Desktop moved into every plan (many small
# distributors still run Desktop) and WhatsApp moved down to Professional.
_STARTER = (
    "qb_sync", "ai_chat", "dashboard", "morning_briefing", "inventory_alerts",
    "insights_reports", "email_inbox", "qb_desktop",
)
_PROFESSIONAL = _STARTER + (
    "logistics_pipeline", "purchasing", "proactive_intelligence",
    "workflow_automation", "finance_workspace", "whatsapp",
)
_ENTERPRISE = _PROFESSIONAL + (
    "compliance", "multi_location", "api_access", "computer_use",
    "dedicated_support",
)


@dataclass(frozen=True)
class Plan:
    id: str
    name: str
    price_monthly_cents: int
    price_yearly_cents: int
    audience: str
    revenue_band_min_cents: int
    revenue_band_max_cents: Optional[int]
    max_users: int
    max_skus: int
    max_locations: int
    features: tuple[str, ...]
    price_monthly_max_cents: Optional[int] = None
    is_public: bool = True
    sort_order: int = 100

    def limit(self, name: str) -> int:
        return {"max_users": self.max_users, "max_skus": self.max_skus,
                "max_locations": self.max_locations}[name]


PLANS: dict[str, Plan] = {
    "starter": Plan(
        id="starter", name="Starter",
        price_monthly_cents=39_900, price_yearly_cents=399_000,
        audience="Distributors with $1M-$3M annual revenue",
        revenue_band_min_cents=100_000_000, revenue_band_max_cents=300_000_000,
        max_users=5, max_skus=1_000, max_locations=1,
        features=_STARTER, sort_order=10,
    ),
    "professional": Plan(
        id="professional", name="Professional",
        price_monthly_cents=69_900, price_yearly_cents=699_000,
        audience="Importers with $3M-$10M annual revenue",
        revenue_band_min_cents=300_000_000, revenue_band_max_cents=1_000_000_000,
        max_users=15, max_skus=5_000, max_locations=3,
        features=_PROFESSIONAL, sort_order=20,
    ),
    "enterprise": Plan(
        id="enterprise", name="Enterprise",
        price_monthly_cents=109_900, price_monthly_max_cents=159_900,
        price_yearly_cents=1_099_000,
        audience="Importers and distributors with $10M-$50M+ annual revenue",
        revenue_band_min_cents=1_000_000_000, revenue_band_max_cents=None,
        max_users=100, max_skus=50_000, max_locations=25,
        features=_ENTERPRISE, sort_order=30,
    ),
    # Legacy plan, kept only so existing subscriptions keep working. It is
    # not offered for sale and grants the Professional feature set.
    "growth": Plan(
        id="growth", name="Growth (legacy)",
        price_monthly_cents=24_900, price_yearly_cents=249_000,
        audience="Legacy plan, no longer sold",
        revenue_band_min_cents=0, revenue_band_max_cents=None,
        max_users=10, max_skus=2_000, max_locations=3,
        features=_PROFESSIONAL, is_public=False, sort_order=90,
    ),
}


def minimum_plan_for(feature: str) -> Optional[Plan]:
    """The cheapest public plan that includes ``feature``."""
    candidates = [p for p in PLANS.values() if p.is_public and feature in p.features]
    return min(candidates, key=lambda p: p.sort_order) if candidates else None


def plan_for_id(plan_id: Optional[str]) -> Optional[Plan]:
    if not isinstance(plan_id, str):
        return None
    return PLANS.get(plan_id)


def has_feature(plan_id: Optional[str], feature: str) -> bool:
    plan = plan_for_id(plan_id)
    return bool(plan and feature in plan.features)


# ── Stripe price IDs from configuration ───────────────────────────────────────
_PRICE_ID = re.compile(r"^price_[A-Za-z0-9]{6,64}$")


def configured_price_id(plan_id: str, billing_period: str) -> Optional[str]:
    """Return STRIPE_PRICE_<PLAN>_<PERIOD> from the environment, if valid.

    Live or test price IDs belong to the deployment, not to source control.
    A malformed value is ignored (and logged) rather than sent to Stripe.
    """
    if billing_period not in ("monthly", "yearly") or not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", plan_id or ""):
        return None
    name = f"STRIPE_PRICE_{plan_id.upper()}_{billing_period.upper()}"
    value = (os.environ.get(name) or "").strip()
    if not value:
        return None
    if not _PRICE_ID.fullmatch(value):
        log.error("A STRIPE_PRICE_* setting is not a valid Stripe price ID; ignoring it")
        return None
    return value


def missing_price_settings() -> list[str]:
    """Names of the Stripe price settings a public plan needs but does not have."""
    return [f"STRIPE_PRICE_{plan_id.upper()}_{period.upper()}"
            for plan_id, plan in PLANS.items() if plan.is_public
            for period in ("monthly", "yearly") if configured_price_id(plan_id, period) is None]


def plan_id_for_configured_price(price_id: str) -> Optional[str]:
    """Reverse lookup for webhooks: which plan does a configured price belong to?"""
    if not isinstance(price_id, str) or not price_id:
        return None
    for plan_id in PLANS:
        for period in ("monthly", "yearly"):
            if configured_price_id(plan_id, period) == price_id:
                return plan_id
    return None


# Sold as names only: nothing in the product does these yet.
_NOT_BUILT = frozenset({"multi_location", "api_access"})
_SWITCHES = {"logistics_pipeline": "logistics_enabled", "purchasing": "logistics_enabled",
             "compliance": "compliance_enabled", "computer_use": "computer_use_enabled"}


def offered_features(plan: Plan) -> list[str]:
    """What a plan can truthfully promise on this server today."""
    from app.config import get_settings

    settings = get_settings()
    return [f for f in plan.features if f not in _NOT_BUILT
            and (f not in _SWITCHES or getattr(settings, _SWITCHES[f], False) is True)]


# ── Serialisation for the API ────────────────────────────────────────────────
def plan_payload(plan: Plan) -> dict:
    offered = offered_features(plan)
    return {
        "id": plan.id,
        "name": plan.name,
        "audience": plan.audience,
        "price_monthly_cents": plan.price_monthly_cents,
        "price_monthly_max_cents": plan.price_monthly_max_cents,
        "price_yearly_cents": plan.price_yearly_cents,
        "revenue_band_min_cents": plan.revenue_band_min_cents,
        "revenue_band_max_cents": plan.revenue_band_max_cents,
        "max_users": plan.max_users,
        "max_skus": plan.max_skus,
        "max_locations": plan.max_locations,
        "entitlements": list(plan.features),
        # Shown to buyers: only what works on this server. These two lists go
        # together, name by name; "entitlements" above can be longer.
        "offered_entitlements": offered,
        "entitlement_labels": [FEATURE_LABELS[f] for f in offered],
        "is_public": plan.is_public,
        "sort_order": plan.sort_order,
    }


# ── Reading the company's plan ────────────────────────────────────────────────
def company_plan_id(company_id: str, db) -> Optional[str]:
    """Latest subscription plan for the tenant (service role, token company)."""
    try:
        rows = (
            db.table("company_subscriptions")
            .select("plan_id,status")
            .eq("company_id", company_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
            .data
        )
    except Exception as exc:
        log.error("Entitlement lookup failed")
        raise HTTPException(
            status_code=503,
            detail="Your plan could not be checked right now. Please try again in a few minutes.",
        ) from exc
    if not isinstance(rows, list):
        raise HTTPException(
            status_code=503,
            detail="Your plan could not be checked right now. Please try again in a few minutes.",
        )
    if not rows:
        return None
    return rows[0].get("plan_id")


def upgrade_detail(feature: str, current_plan_id: Optional[str]) -> dict:
    needed = minimum_plan_for(feature)
    label = FEATURE_LABELS.get(feature, feature)
    current = plan_for_id(current_plan_id)
    return {
        "code": "plan_upgrade_required",
        "feature": feature,
        "feature_label": label,
        "current_plan": current.id if current else current_plan_id,
        "required_plan": needed.id if needed else None,
        "message": (
            f"{label} is included in the {needed.name} plan. "
            "The account owner can upgrade in Settings > Billing."
            if needed else f"{label} is not available on any plan right now."
        ),
    }


def _db_when_billing_enabled(request: Request):
    """The database client, opened only when billing is on.

    With billing off the plan checks are no-ops, so they must not need (or
    fail on) a database connection. Honours ``app.dependency_overrides`` for
    ``get_db`` so tests that switch billing on still use their fake database.
    """
    if not get_settings().billing_enabled:
        return None
    provider = request.app.dependency_overrides.get(get_db, get_db)
    return provider()


def require_entitlement(feature: str):
    """FastAPI dependency factory: 403 unless the tenant's plan includes ``feature``."""
    if feature not in FEATURE_LABELS:
        raise ValueError(f"Unknown entitlement feature: {feature}")

    def require_entitlement_check(
        user: dict = Depends(get_current_user),
        db=Depends(_db_when_billing_enabled),
    ) -> dict:
        if not get_settings().billing_enabled:
            return {"feature": feature, "plan": None, "billing": "disabled"}
        company_id = user.get("company_id") if isinstance(user, dict) else None
        if not company_id:
            raise HTTPException(status_code=400, detail="User has no associated company")
        plan_id = company_plan_id(company_id, db)
        if plan_id is None:
            raise HTTPException(
                status_code=402,
                detail="No active subscription. Please subscribe to continue.",
            )
        if not has_feature(plan_id, feature):
            raise HTTPException(status_code=403, detail=upgrade_detail(feature, plan_id))
        return {"feature": feature, "plan": plan_id}

    require_entitlement_check.__qualname__ = f"require_entitlement.<{feature}>"
    return require_entitlement_check


def check_limit(plan_id: Optional[str], limit_name: str, current_count: int) -> None:
    """Raise 403 when adding one more item would exceed the plan's limit.

    Billing disabled -> no limit. Unknown plan -> fail closed.
    """
    if not get_settings().billing_enabled or plan_id is None:
        return
    plan = plan_for_id(plan_id)
    if plan is None:
        raise HTTPException(status_code=403, detail={
            "code": "plan_unknown", "message": "Your plan could not be identified."})
    allowed = plan.limit(limit_name)
    if current_count + 1 > allowed:
        better = [p for p in PLANS.values() if p.is_public and p.limit(limit_name) > allowed]
        nxt = min(better, key=lambda p: p.sort_order) if better else None
        raise HTTPException(status_code=403, detail={
            "code": "plan_limit_reached",
            "limit": limit_name,
            "allowed": allowed,
            "current_plan": plan.id,
            "required_plan": nxt.id if nxt else None,
            "message": (
                f"Your {plan.name} plan allows {allowed} "
                f"{limit_name.removeprefix('max_').replace('_', ' ')}. "
                + (f"Upgrade to {nxt.name} in Settings > Billing for more." if nxt
                   else "Contact support to raise this limit.")
            ),
        })


def require_user_seat_available():
    """Dependency factory: refuse an invitation beyond the plan's user limit.

    No-op while billing is off. Counts only the token company's users; a read
    failure blocks the invitation rather than skipping the limit.
    """

    def require_entitlement_seat_check(
        user: dict = Depends(get_current_user),
        db=Depends(_db_when_billing_enabled),
    ) -> None:
        if not get_settings().billing_enabled:
            return None
        company_id = user.get("company_id") if isinstance(user, dict) else None
        if not company_id:
            raise HTTPException(status_code=400, detail="User has no associated company")
        plan_id = company_plan_id(company_id, db)
        try:
            # Seats are occupied only by active members: deactivating someone
            # (team.py sets is_active = false) frees their seat.
            rows = (db.table("users").select("id").eq("company_id", company_id)
                    .eq("is_active", True).execute().data)
        except Exception:
            raise HTTPException(status_code=503, detail="Account lookup unavailable") from None
        if not isinstance(rows, list):
            raise HTTPException(status_code=503, detail="Account lookup unavailable")
        check_limit(plan_id, "max_users", len(rows))
        return None

    require_entitlement_seat_check.__qualname__ = "require_entitlement.<limit:max_users>"
    return require_entitlement_seat_check
