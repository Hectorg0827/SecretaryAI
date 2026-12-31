"""
Food Importer industry module — a deliberately small second module.

It exists to prove the IndustryModule contract: a company whose
``industry_module`` is ``food_import`` gets food-importer terminology, KPIs,
scoring, causal trees, workflows, pricing, compliance and benchmarks without
any change to core platform code. Only ``loader._REGISTRY`` names it.

Thresholds and benchmark figures here are configuration defaults for
illustration, not sourced industry statistics; each benchmark says so in its
``source`` field so Lola never presents them as published data.
"""
from __future__ import annotations

from app.industry_modules.base import (
    CausalNode,
    CausalTree,
    ComplianceItem,
    IndustryBenchmark,
    IndustryModule,
    IndustryProfile,
    KPIDefinition,
    PricingConfig,
    ScoringConfig,
    WorkflowDefinition,
    WorkflowStep,
)

_UNSOURCED = "Lion BI configuration default (not a published industry statistic)"


class FoodImportModule(IndustryModule):
    """Specialty food importers selling to grocers, delis and food service."""

    # 1. Profile
    def get_profile(self) -> IndustryProfile:
        return IndustryProfile(
            name="Specialty Food Import",
            slug="food_import",
            description=(
                "Importers of shelf-stable and chilled specialty foods selling to "
                "grocers, delis, restaurants and food-service distributors."
            ),
            business_model="B2B import and distribution",
            unit_of_measure="cartons",
            typical_order_cycle_days=21,
            primary_data_source="quickbooks",
            regulatory_bodies=["FDA", "USDA", "CBP"],
            supported_languages=["English", "Spanish"],
        )

    # 2. Entity schema
    def get_entity_schema(self) -> dict[str, dict]:
        return {
            "account": {
                "name": "str — grocer, deli, restaurant or food-service buyer",
                "channel": "str — retail / food service / distributor",
                "payment_terms": "str — net30, net15, COD, etc.",
            },
            "product": {
                "name": "str — product name",
                "sku": "str — stock keeping unit",
                "carton_pack": "int — units per carton",
                "shelf_life_days": "int — shelf life from production",
                "storage": "str — ambient / chilled / frozen",
            },
            "lot": {
                "lot_code": "str — producer lot code",
                "best_before": "date",
                "cartons": "int",
            },
            "order": {
                "customer_name": "str",
                "order_date": "date",
                "total_amount": "decimal",
                "items": "list[{name, quantity, unit_price, amount}]",
            },
        }

    # 3. KPIs
    def get_kpi_definitions(self) -> dict[str, KPIDefinition]:
        return {
            "dormant_account_days": KPIDefinition(
                name="Dormant Buyer",
                description="Days since a buyer last placed an order",
                formula="today - last_order_date",
                unit="days",
                warning_threshold=30.0,
                critical_threshold=45.0,
                alert_direction="above",
                applicable_roles=["owner", "manager", "sales_rep"],
                calculation_frequency="daily",
            ),
            "weeks_of_supply": KPIDefinition(
                name="Weeks of Supply",
                description="Cartons on hand divided by weekly sell-through",
                formula="on_hand_cartons / avg_weekly_cartons",
                unit="weeks",
                warning_threshold=6.0,
                critical_threshold=3.0,
                alert_direction="below",
                applicable_roles=["owner", "manager", "back_office"],
                calculation_frequency="daily",
            ),
            "days_to_best_before": KPIDefinition(
                name="Days to Best-Before",
                description="Days until the oldest lot on hand reaches its best-before date",
                formula="min(lot.best_before) - today",
                unit="days",
                warning_threshold=60.0,
                critical_threshold=30.0,
                alert_direction="below",
                applicable_roles=["owner", "manager", "back_office"],
                calculation_frequency="daily",
            ),
        }

    # 4. Scoring
    def get_scoring_config(self) -> dict[str, ScoringConfig]:
        return {
            "account_health": ScoringConfig(
                score_name="account_health",
                components=[
                    {"name": "recency", "weight": 60,
                     "rules": [{"condition": "days_since > 45", "penalty": 35},
                               {"condition": "days_since > 30", "penalty": 15}]},
                    {"name": "trend", "weight": 40,
                     "rules": [{"condition": "decline_pct > 25", "penalty": 20}]},
                ],
                status_boundaries={"healthy": 75, "slowing": 50, "at_risk": 25, "dormant": 0},
            ),
            "inventory_health": ScoringConfig(
                score_name="inventory_health",
                components=[
                    {"name": "weeks_of_supply", "weight": 100,
                     "rules": [{"condition": "weeks <= 3", "status": "critical"},
                               {"condition": "weeks <= 6", "status": "low"}]},
                ],
                status_boundaries={"healthy": 6, "low": 3, "critical": 0},
            ),
        }

    # 5. Causal trees
    def get_causal_trees(self) -> dict[str, CausalTree]:
        return {
            "inventory_writeoff_risk": CausalTree(
                trigger="inventory_writeoff_risk",
                entity_type="inventory_item",
                root_node_id="check_best_before",
                nodes={
                    "check_best_before": CausalNode(
                        id="check_best_before",
                        condition="Does the oldest lot reach best-before within 30 days?",
                        condition_key="days_to_best_before",
                        condition_op="lt",
                        condition_value=30,
                        true_branch=None,
                        true_conclusion="short_dated_stock",
                        true_action="Offer the short-dated lot to food-service buyers first (needs approval)",
                        false_branch="check_sell_through",
                        false_conclusion=None,
                        false_action=None,
                    ),
                    "check_sell_through": CausalNode(
                        id="check_sell_through",
                        condition="Has weekly sell-through fallen more than 25%?",
                        condition_key="sell_through_decline_pct",
                        condition_op="gt",
                        condition_value=25,
                        true_branch=None,
                        true_conclusion="demand_slowdown",
                        true_action="Review the next purchase order quantity before it is placed",
                        false_branch=None,
                        false_conclusion="no_clear_cause",
                        false_action="Keep watching; no action recommended",
                    ),
                },
            ),
        }

    # 6. Workflows
    def get_workflow_definitions(self) -> dict[str, WorkflowDefinition]:
        return {
            "short_dated_lot": WorkflowDefinition(
                name="Short-dated lot",
                slug="short_dated_lot",
                description="Flag a lot nearing best-before and draft an offer for approval",
                steps=[
                    WorkflowStep(
                        step_id="flag", name="Flag the lot",
                        description="Tell the owner which lot is nearing best-before",
                        trigger="days_to_best_before < 30", action_type="notify",
                        autonomy_tier=1, next_step_on_success="draft_offer",
                        next_step_on_failure=None, timeout_hours=None,
                    ),
                    WorkflowStep(
                        step_id="draft_offer", name="Draft an offer",
                        description="Draft an email offer to food-service buyers; a person approves it",
                        trigger="flag completed", action_type="draft_email",
                        autonomy_tier=2, next_step_on_success=None,
                        next_step_on_failure=None, timeout_hours=48,
                    ),
                ],
            ),
        }

    # 7. Pricing
    def get_pricing_config(self) -> PricingConfig:
        return PricingConfig(
            margin_method="margin_pct",
            standard_tiers=[
                {"name": "Retail", "min_revenue": 0, "discount_pct": 0},
                {"name": "Food service", "min_revenue": 25000, "discount_pct": 3},
                {"name": "Distributor", "min_revenue": 100000, "discount_pct": 8},
            ],
            landed_cost_components=[
                "product_cost", "ocean_freight", "duties", "customs_broker_fee",
                "cold_chain_storage", "inland_freight", "insurance",
            ],
            excise_tax_applicable=False,
            price_elasticity_model="none",
        )

    # 8. Compliance
    def get_compliance_calendar(self) -> list[ComplianceItem]:
        return [
            ComplianceItem(
                name="FDA Food Facility Registration",
                license_type="food_facility_registration",
                issuing_body="FDA",
                renewal_period_months=24,
                alert_days_before=[90, 60, 30, 7],
                applicable_states=[],
                documentation_required=["FDA registration number"],
            ),
            ComplianceItem(
                name="FSVP Importer Records Review",
                license_type="fsvp",
                issuing_body="FDA",
                renewal_period_months=36,
                alert_days_before=[60, 30],
                applicable_states=[],
                documentation_required=["Foreign supplier verification records"],
            ),
        ]

    # 9. Terminology
    def get_terminology(self) -> dict[str, str]:
        return {
            "account": "buyer",
            "supplier": "producer",
            "product": "item",
            "order": "order",
            "invoice": "invoice",
            "purchase_order": "purchase order",
            "unit_of_measure": "cartons",
            "unit_singular": "carton",
            "sell_rate_label": "sell-through",
            "lead_time_label": "import lead time",
            "reorder_label": "reorder point",
            "critical_stock_label": "critically low",
            "low_stock_label": "running low",
            "dormant_threshold_label": "dormant (45+ days since last order)",
            "revenue_label": "sales revenue",
            "margin_label": "gross margin",
            "territory_label": "region",
            "landed_cost": "landed cost",
            "compliance_body": "FDA",
        }

    # 10. Benchmarks
    def get_benchmarks(self) -> list[IndustryBenchmark]:
        return [
            IndustryBenchmark(
                metric_name="days_sales_outstanding",
                description="Average days to collect payment after invoicing",
                industry_average=35.0,
                top_quartile=25.0,
                unit="days",
                source=_UNSOURCED,
                impact_template="Your DSO is {company_value} days; {impact_value} is tied up in receivables.",
            ),
        ]
