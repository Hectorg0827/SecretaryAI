"""A test run must not start one day and finish the next."""
from datetime import datetime

import pytest

from conftest import seconds_to_wait


@pytest.mark.parametrize("clock,wait", [
    ((23, 59, 30), 31), ((23, 56, 0), 241), ((23, 55, 59), 0), ((0, 0, 0), 0), ((12, 0, 0), 0),
])
def test_waits_only_just_before_midnight(clock, wait):
    assert seconds_to_wait(datetime(2026, 12, 30, *clock)) == wait
