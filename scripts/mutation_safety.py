"""Mutation-test the safety workstream guards by deliberately undoing each one.

CI script, not production code. Restores every source file in finally.
A mutant passes only if the targeted test fails with the expected count.
Run from anywhere: python3 scripts/mutation_safety.py
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (name, file, needle, mutant, test file, -k selector, expected failures)
CASES = [
    ("kill switch fails open on unreadable state",
     "backend/app/safety/kill_switch.py",
     'return AutomationState(True, "unavailable", "Automation state could not be read")',
     'return AutomationState(False, "unavailable", "Automation state could not be read")',
     "tests/test_kill_switch.py", "test_fail_closed_when_state_unreadable", 1),
    ("platform emergency stop ignored",
     "backend/app/safety/kill_switch.py",
     'return os.getenv("SECRETARYAI_EMERGENCY_STOP", "").strip().lower() in _TRUE',
     'return False',
     "tests/test_kill_switch.py", "emergency_stop", 2),
    ("ActionEngine ignores kill switch",
     "backend/app/actions/engine.py",
     "        if state.paused:\n            try:",
     "        if False and state.paused:\n            try:",
     "tests/test_kill_switch.py", "test_action_engine_blocks_every_level_when_paused", 1),
    ("watchdog allowlist bypass",
     "backend/app/safety/outbound_watchdog.py",
     'return block("W4_recipients", f"\'{raw}\' is not on the allowlist")\n\n        text',
     'external.append(who)\n\n        text',
     "tests/test_outbound_watchdog.py", "test_recipient_not_on_allowlist_blocked", 2),
    ("gateway skips watchdog after claim",
     "backend/app/workflows/approved_execution.py",
     "        watchdog.enforce(outbound)\n",
     "        pass\n",
     "tests/test_outbound_watchdog.py", "test_gateway_finalizes_failed", 1),
    ("browser submit guard lets POST through",
     "backend/app/playwright_runner/submit_guard.py",
     "        if method.upper() in SAFE_METHODS:",
     "        if True or method.upper() in SAFE_METHODS:",
     "tests/test_playwright/test_submit_guard.py", "mutating_requests_are_blocked", 4),
    ("recipe approval without previews",
     "backend/app/feature_builder/service.py",
     '        if not progress["eligible_for_approval"]:',
     '        if False and not progress["eligible_for_approval"]:',
     "tests/test_feature_builder.py", "test_approval_requires_n_previews_and_owner", 1),
]


def main() -> None:
    for name, filename, needle, mutant, test_file, selector, expected in CASES:
        path = ROOT / filename
        original = path.read_text(encoding="utf-8")
        if needle not in original:
            raise RuntimeError(f"Mutation target moved: {name}")
        try:
            path.write_text(original.replace(needle, mutant, 1), encoding="utf-8")
            run = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                 test_file, "-k", selector],
                cwd=ROOT / "backend", text=True, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, timeout=180, check=False,
            )
        finally:
            path.write_text(original, encoding="utf-8")
        failures = re.findall(r"(\d+) failed", run.stdout)
        if run.returncode == 0 or not failures or int(failures[-1]) != expected:
            print(run.stdout[-3000:], file=sys.stderr)
            raise RuntimeError(f"Mutation NOT killed correctly: {name}; expected {expected} failed")
        print(f"PASS: {name} mutant killed by {expected} failing test(s)")
    print("PASS: all safety-workstream mutants were killed")


if __name__ == "__main__":
    main()
