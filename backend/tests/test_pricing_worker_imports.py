"""A fresh Celery worker must import the pricing task modules on their own.

Each import runs in a NEW interpreter, so an earlier API import in the test
process cannot hide a circular import between the scheduler and the
eagerly-mounted insight routes.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("module", [
    "tasks.pricing_health",
    "app.scheduler.pricing_health",
    "app.intelligence.pricing.sources",
    "app.ai.pricing_tools",
])
def test_module_imports_in_fresh_process(module):
    result = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        cwd=BACKEND, env=dict(os.environ), capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr[-2000:]
