"""Guard: one migration version must mean one migration across both roots.

supabase/migrations and backend/supabase/migrations are separate today, but if
they are ever unified into one Supabase migration ledger a version used by two
different files would collide. Run with:
    python3 -m unittest discover -s scripts -p test_check_migration_source_parity.py -v
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "check_migration_source_parity", ROOT / "scripts" / "check_migration_source_parity.py"
)
parity = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(parity)

PRIMARY = ROOT / "supabase" / "migrations"
BACKEND = ROOT / "backend" / "supabase" / "migrations"


class CrossRootVersionGuardTest(unittest.TestCase):
    def test_repository_has_no_new_cross_root_version_collision(self) -> None:
        self.assertEqual(parity.cross_root_version_collisions(PRIMARY, BACKEND), [])

    def test_lock_trigger_search_path_no_longer_shares_price_posting_version(self) -> None:
        self.assertFalse(list(PRIMARY.glob("20261115030000_*.sql")))
        self.assertTrue((PRIMARY / "20261115030500_lock_trigger_function_search_path.sql").is_file())
        self.assertTrue((BACKEND / "20261115030000_price_posting_preparation_ledger.sql").is_file())
        self.assertFalse(list(BACKEND.glob("20261115030500_*.sql")))

    def test_every_shared_version_is_a_mirror_or_frozen_legacy_exception(self) -> None:
        primary = {p.name.split("_", 1)[0]: p for p in PRIMARY.glob("*.sql")}
        backend = {p.name.split("_", 1)[0]: p for p in BACKEND.glob("*.sql")}
        legacy = {v: (a, b) for v, a, b in parity.KNOWN_LEGACY_CROSS_ROOT_COLLISIONS}
        for version in sorted(primary.keys() & backend.keys()):
            a, b = primary[version], backend[version]
            with self.subTest(version=version):
                if version in legacy:
                    self.assertEqual((a.name, b.name), legacy[version])
                else:
                    self.assertEqual(a.name, b.name)
                    self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_frozen_legacy_exceptions_still_exist(self) -> None:
        # Once a legacy collision is resolved, delete it from the list so the
        # exception cannot silently cover a future file with the same name.
        for _version, primary_name, backend_name in parity.KNOWN_LEGACY_CROSS_ROOT_COLLISIONS:
            with self.subTest(primary=primary_name):
                self.assertTrue((PRIMARY / primary_name).is_file())
                self.assertTrue((BACKEND / backend_name).is_file())

    def _roots(self, primary_files: dict[str, str], backend_files: dict[str, str]):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        a = Path(tmp.name) / "supabase" / "migrations"
        b = Path(tmp.name) / "backend" / "supabase" / "migrations"
        a.mkdir(parents=True)
        b.mkdir(parents=True)
        for name, body in primary_files.items():
            (a / name).write_text(body)
        for name, body in backend_files.items():
            (b / name).write_text(body)
        return a, b

    def test_different_files_with_same_version_fail(self) -> None:
        a, b = self._roots(
            {"20261115030000_lock_trigger_function_search_path.sql": "select 1;"},
            {"20261115030000_price_posting_preparation_ledger.sql": "select 2;"},
        )
        errors = parity.cross_root_version_collisions(a, b)
        self.assertEqual(len(errors), 1)
        self.assertIn("20261115030000", errors[0])

    def test_same_name_but_different_bytes_fail(self) -> None:
        a, b = self._roots(
            {"20261017010000_stock_ledger.sql": "select 1;"},
            {"20261017010000_stock_ledger.sql": "select 2;"},
        )
        self.assertEqual(len(parity.cross_root_version_collisions(a, b)), 1)

    def test_byte_identical_mirror_passes(self) -> None:
        a, b = self._roots(
            {"20261017010000_stock_ledger.sql": "select 1;"},
            {"20261017010000_stock_ledger.sql": "select 1;"},
        )
        self.assertEqual(parity.cross_root_version_collisions(a, b), [])

    def test_distinct_versions_pass(self) -> None:
        a, b = self._roots(
            {"20261115030500_lock_trigger_function_search_path.sql": "select 1;"},
            {"20261115030000_price_posting_preparation_ledger.sql": "select 2;"},
        )
        self.assertEqual(parity.cross_root_version_collisions(a, b), [])


if __name__ == "__main__":
    unittest.main()
