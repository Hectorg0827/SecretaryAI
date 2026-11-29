# Staging deploy compatibility check — `claude/charming-pasteur-lcflqm` @ 033b1a0

Compared against what staging runs now (`6ecc212`, 292 commits behind) and the
live staging Supabase `xerktvdgjvjozvckjyfp` schema (read-only queries, 2026-11-29).

| Area | Finding | Risk |
|---|---|---|
| Startup / required settings | Two new startup gates (`SECRETARYAI_RESTRICTED_REGISTRAR_ENABLED`, `SECRETARYAI_ENFORCE_RUNTIME_DB_ROLE_AUDIT`) default **off** and are not set on staging. Existing DATABASE_URL rule now also accepts `secretary_runtime.<ref>`. | None |
| Python / npm dependencies | `backend/requirements.txt` identical; frontend only bumps dev-only typescript-eslint to 8.74.0. | None |
| Hourly read-only snapshot job | `tasks/staging_snapshot_job.py`, `Dockerfile.snapshot`, `dashboard_snapshot.py` unchanged. | None |
| Columns on existing tables (`pricing_price_book`, `policy_rules`, `audit_events`, `report_snapshots`) | All referenced columns exist. | None |
| New tables missing on staging | `compliance_price_posting_{rule_versions,rule_reviews,preparations,external_references}`, `pricing_accounting_{capture_bindings,price_observations}`; RPCs `create_price_posting_preparation`, `record_price_posting_rule_review`, `record_price_posting_external_reference`. Used only by on-request Compliance price-posting endpoints (no scheduler/startup use); they fail closed with 503 "unavailable". | Compliance page price-posting panels show "unavailable" until the 7 `20261115*` migrations are applied to staging |
| Pre-existing gaps (also missing for current staging code) | `connector_tasks`, `emails`, `uploaded_reports` | Unchanged by this deploy |

Verdict: safe to deploy to staging as-is; the Compliance price-posting panels stay
unavailable until a separately approved migration step.
