#!/usr/bin/env python3
"""Fast, local-only change-hygiene gate for Lion BI pull requests.

Does not connect to databases or external providers. This is a preliminary
gate; it never substitutes for the full CI, CodeQL, hosted acceptance, or
human release approval.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import re
from pathlib import Path

ACTIVE_ROOTS = ("supabase/migrations/", "backend/supabase/migrations/", "staging_supabase/supabase/migrations/")
MIGRATION_NAME = re.compile(r"^(?P<version>[0-9]{14})_[a-z0-9_]+\.sql$")

# One-time, owner-approved exception (2026-11-30; docs/ACTION_PLAN_TO_LAUNCH.md
# step 1.3). These 11 legacy migrations were hardened in place on 2026-10-24,
# before this guard existed. Each file's current bytes are the recorded source
# of a migration applied on SecretaryAI staging (staging_supabase/manifest.json,
# kind "remote_applied_verified"), so reverting them would contradict that
# evidence and break check_staging_migration_bundle.py. The exception covers
# only an in-place modification ("M") whose resulting bytes equal the pinned
# SHA-256; any other edit, deletion, rename or type change stays blocked.
# Never extend this list: new schema changes need a new versioned migration.
REVIEWED_HISTORICAL_EDITS = {
    "backend/supabase/migrations/20250325000001_billing.sql": "2e6984cc642307f383d79bef9504508dd661a5297764983060bc1f441b72d824",
    "backend/supabase/migrations/20250325000003_compliance.sql": "6778354073247c505b96d6fbefcc4f00e2a525e443f971d4e7eaebf5bd4cbef4",
    "backend/supabase/migrations/20250327000005_procurement_cycles.sql": "eb0ec0f420ecb1e46ae7f0e0652793bd191edd84715572743c7aab53af50fb2f",
    "backend/supabase/migrations/20250328000007_phase1_schema.sql": "e79dbf6eff80627a9f154d022202f76a77cb15c5c147971b9ee7636eb31c7421",
    "backend/supabase/migrations/20250331000009_phase6_ingestion.sql": "ccf0485e9b67fdc2b762a5d2fa50120aa970427bece739587c3ad92a52028b8f",
    "backend/supabase/migrations/20250331000010_phase7_cu.sql": "70afa7ad5e440ea593dbb826c67b076874e53c09c3d38fdaeab6533b4d37118a",
    "supabase/migrations/20250322000000_draft_expiry.sql": "079bc9a57285846097733116fcde72fc4594bd6f45cf16bf8e8d9523cd34a5b0",
    "supabase/migrations/20250325000000_report_snapshots.sql": "1b45d4f8a2f38e543ce2edd6361cc1b6462171877a50027ac83921cf0b1c44f3",
    "supabase/migrations/20250325000001_memory.sql": "c3df7d1e6c2f28e926e8325df2132fa515785db54f28c5b425ac1b12d5fac230",
    "supabase/migrations/20250325000002_feed_events.sql": "b4574c3cc8586a5aea86cc027d3bed21872d2ccf745306307d0fc5fba0aea644",
    "supabase/migrations/20250325000003_workflows.sql": "ccaad1697459f7296fcdcb127ac6d496e640d84df1f3e3720a7087c542f7fb84",
}


def _is_reviewed_historical_edit(operation: str, path: str, root: Path) -> bool:
    pinned = REVIEWED_HISTORICAL_EDITS.get(path)
    if operation != "M" or pinned is None:
        return False
    target = root / path
    return target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == pinned


def check_changes(changes: list[tuple[str, str]], root: Path) -> tuple[list[str], set[str]]:
    errors: list[str] = []
    touched: set[str] = set()

    for status, path in changes:
        path = path.removeprefix("./")
        if path.startswith("backend/"):
            touched.add("backend")
        if path.startswith("frontend/"):
            touched.add("frontend")
        if path.startswith("docs/"):
            touched.add("docs")
        if "lola" in path.lower():
            touched.add("lola")

        active_root = next((prefix for prefix in ACTIVE_ROOTS if path.startswith(prefix)), None)
        if not active_root or not path.endswith(".sql"):
            continue
        touched.add("active-migrations")
        operation = status[0].upper() if status else "?"
        if _is_reviewed_historical_edit(operation, path, root):
            touched.add("owner-approved-pinned-historical-edit")
            continue
        if operation in {"M", "D", "R", "T"}:
            errors.append(
                f"{path}: historical migration modified/deleted/renamed; "
                "use a newly versioned additive migration and independent schema review"
            )
            continue
        if operation != "A":
            continue
        relative_path = path[len(active_root):]
        if "/" in relative_path:
            errors.append(f"{path}: migration SQL must be a direct child of {active_root}")
            continue
        name = Path(path).name
        match = MIGRATION_NAME.fullmatch(name)
        if not match:
            errors.append(f"{path}: added migration must use YYYYMMDDHHMMSS_description.sql")
            continue
        version = match.group("version")
        try:
            datetime.strptime(version, "%Y%m%d%H%M%S")
        except ValueError:
            errors.append(f"{path}: migration timestamp is not a real calendar date/time")
            continue
        migrations_dir = root / active_root
        if migrations_dir.is_dir():
            conflicts = sorted(
                item.name for item in migrations_dir.glob("*.sql")
                if item.name != name and item.name.startswith(version + "_")
            )
            if conflicts:
                errors.append(
                    f"{path}: duplicate version {version} within {active_root}: "
                    + ", ".join(conflicts)
                )
    return errors, touched



def check_migration_tree(root: Path) -> list[str]:
    """Verify version uniqueness across each complete integration checkout.

    Checking all migration files (not just the PR diff) makes a combined
    integration checkout detect colliding versions from independently green PRs.
    A passing PR-head check is not a substitute for strict required checks,
    independently approved integration, or authenticated database acceptance.
    """
    errors: list[str] = []
    for active_root in ACTIVE_ROOTS:
        migration_dir = root / active_root
        if not migration_dir.is_dir():
            continue
        # merge_group skips the PR diff check, so inspect nested SQL too.
        # Supabase only replays direct children of its migrations directory.
        for nested in sorted(migration_dir.rglob("*.sql")):
            if nested.parent != migration_dir:
                relative = nested.relative_to(migration_dir).as_posix()
                errors.append(
                    f"{active_root}{relative}: migration SQL must be a direct child of {active_root}"
                )
        versions: dict[str, list[str]] = {}
        for sql in sorted(migration_dir.glob("*.sql")):
            match = MIGRATION_NAME.fullmatch(sql.name)
            if not match:
                errors.append(f"{active_root}{sql.name}: malformed migration name")
                continue
            version = match.group("version")
            try:
                datetime.strptime(version, "%Y%m%d%H%M%S")
            except ValueError:
                errors.append(f"{active_root}{sql.name}: invalid migration timestamp")
            versions.setdefault(version, []).append(sql.name)
        for version, names in sorted(versions.items()):
            if len(names) > 1:
                errors.append(
                    f"{active_root}: duplicate migration version {version}: "
                    + ", ".join(names)
                )
    return errors


def parse_change_list(value: str) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for line in value.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise ValueError("Unexpected git diff --name-status input")
        result.append((parts[0], parts[1]))
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--changes", type=Path)
    parser.add_argument("--check-tree", action="store_true", help="Validate entire integration checkout")
    parser.add_argument("--root", type=Path, default=Path("."))
    args = parser.parse_args()

    if not args.changes and not args.check_tree:
        parser.error("specify --changes and/or --check-tree")
    changes = parse_change_list(args.changes.read_text(encoding="utf-8")) if args.changes else []
    errors, touched = check_changes(changes, args.root)
    if args.check_tree:
        errors.extend(check_migration_tree(args.root))
    print(f"PR fast preflight: {len(changes)} changed files; surfaces: {', '.join(sorted(touched)) or 'none'}")
    if errors:
        for error in errors:
            print("BLOCKED: " + error)
        print("This fast check is not approval to edit historical applied migrations.")
        return 1
    print("PASS: migration hygiene only. Full CI, CodeQL, strict up-to-date integration checks, and independent review still required.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
