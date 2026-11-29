#!/usr/bin/env python3
"""Read-only consistency check for SecretaryAI's three SQL source trees.

This does not validate all legacy migrations or repair remote history. The
manual V1-V16 chain is canonical ONLY for the disposable PostgreSQL tests.
The Supabase CLI root must be selected separately before db push.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import sys

MANUAL_TO_SUPABASE = {
    "schema.sql": "20240101000000_initial_schema.sql",
    "schema_v2_additions.sql": "20240601000000_v2_additions.sql",
    "schema_v3_integrations.sql": "20240901000000_v3_integrations.sql",
    "schema_v4_connector_secret_digest.sql": "20261017000000_connector_install_secret_digest.sql",
    "schema_v5_stock_ledger.sql": "20261017010000_stock_ledger.sql",
    "schema_v6_purchasing_receiving.sql": "20261017020000_purchasing_receiving.sql",
    "schema_v7_purchasing_evidence.sql": "20261017030000_purchasing_evidence.sql",
    "schema_v8_evidence_integrity.sql": "20261017040000_evidence_integrity.sql",
    "schema_v9_malware_review.sql": "20261017050000_malware_review.sql",
    "schema_v10_agent_execution_ledger.sql": "20261024015157_agent_execution_ledger.sql",
    "schema_v11_atomic_agent_execution_claims.sql": "20261024015412_atomic_agent_execution_claims.sql",
    "schema_v12_dedicated_execution_role.sql": "20261024020218_dedicated_execution_role.sql",
    "schema_v13_atomic_durable_draft_approval.sql": "20261024021157_atomic_durable_draft_approval.sql",
    "schema_v14_immutable_approved_email_payload.sql": "20261024023612_immutable_approved_email_payload.sql",
    "schema_v15_staging_email_allowlist_claim.sql": "20261024025115_staging_email_allowlist_claim.sql",
    "schema_v16_trigger_function_search_paths.sql": "20261024041600_trigger_function_search_paths.sql",
}


# Versions that already exist in BOTH supabase/migrations and
# backend/supabase/migrations as DIFFERENT files. They predate this guard and are
# referenced by audited staging evidence, so they are frozen here instead of
# renamed. This list may only shrink: a new cross-root collision fails.
KNOWN_LEGACY_CROSS_ROOT_COLLISIONS = frozenset({
    ("20250325000000", "20250325000000_report_snapshots.sql", "20250325000000_core_schema.sql"),
    ("20250325000001", "20250325000001_memory.sql", "20250325000001_billing.sql"),
    ("20250325000003", "20250325000003_workflows.sql", "20250325000003_compliance.sql"),
})


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cross_root_version_collisions(primary: Path, secondary: Path) -> list[str]:
    """Report versions used by different SQL files in the two migration roots.

    If both roots are ever merged into one Supabase ledger, one version must
    mean one migration. A byte-identical mirror (same file name, same SHA-256)
    collapses to a single entry and is allowed; anything else is a collision.
    """
    def by_version(root: Path) -> dict[str, list[Path]]:
        found: dict[str, list[Path]] = {}
        for path in sorted(root.glob("*.sql")):
            found.setdefault(path.name.split("_", 1)[0], []).append(path)
        return found

    left, right = by_version(primary), by_version(secondary)
    errors: list[str] = []
    for version in sorted(left.keys() & right.keys()):
        a_files, b_files = left[version], right[version]
        if (
            len(a_files) == len(b_files) == 1
            and a_files[0].name == b_files[0].name
            and file_hash(a_files[0]) == file_hash(b_files[0])
        ):
            continue
        if len(a_files) == len(b_files) == 1 and (
            version, a_files[0].name, b_files[0].name
        ) in KNOWN_LEGACY_CROSS_ROOT_COLLISIONS:
            continue
        errors.append(
            f"Version {version} used by different migrations in both roots: "
            + ", ".join(f"supabase/migrations/{p.name}" for p in a_files)
            + " vs "
            + ", ".join(f"backend/supabase/migrations/{p.name}" for p in b_files)
        )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    root = args.root
    primary = root / "supabase" / "migrations"
    secondary = root / "backend" / "supabase" / "migrations"
    manual = root / "database"

    errors: list[str] = []
    for name, target in MANUAL_TO_SUPABASE.items():
        a, b = manual / name, primary / target
        if not a.is_file() or not b.is_file():
            errors.append(f"Missing manual/primary pair: {a} / {b}")
        elif file_hash(a) != file_hash(b):
            errors.append(f"Different SQL in manual/primary pair: {name} / {target}")
        if name not in (
            "schema.sql", "schema_v2_additions.sql", "schema_v3_integrations.sql"
        ):
            other = secondary / target
            if not other.is_file():
                errors.append(f"Missing backend migration copy: {target}")
            elif b.is_file() and file_hash(b) != file_hash(other):
                errors.append(f"Different SQL in primary/backend copy: {target}")

    primary_names = {p.name for p in primary.glob("*.sql")}
    secondary_names = {p.name for p in secondary.glob("*.sql")}
    for name in sorted(primary_names & secondary_names):
        if file_hash(primary / name) != file_hash(secondary / name):
            errors.append(f"Different SQL in shared migration: {name}")
    for location, names in ((primary, primary_names), (secondary, secondary_names)):
        versions = [name.split("_", 1)[0] for name in names]
        if len(set(versions)) != len(versions):
            errors.append(f"Duplicate migration version in {location}")
    errors.extend(cross_root_version_collisions(primary, secondary))

    if errors:
        for error in errors:
            print("MIGRATION SOURCE DRIFT:", error, file=sys.stderr)
        return 1

    unmapped = primary_names - set(MANUAL_TO_SUPABASE.values())
    backend_only = secondary_names - primary_names
    print(f"V1-V16 content parity verified: {len(MANUAL_TO_SUPABASE)} source pairs")
    print(f"Primary-root migrations outside V1-V16: {len(unmapped)}")
    print(f"Backend-only migrations: {len(backend_only)}")
    print("PASS for source parity ONLY. Do not infer deployed-schema parity.")
    print("Do not run db push/repair until legacy migrations and remote versions are reconciled.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
