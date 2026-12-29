# SPDX-License-Identifier: GPL-3.0-only
"""Story P4-04: the retry schedule, dead after 10, cleanup cutoff. Pure, no bench."""

import importlib.util
from datetime import datetime, timedelta
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
	"retry", Path(__file__).resolve().parents[1] / "sarathi_erp_adapter" / "retry.py"
)
rt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rt)
NOW = datetime(2026, 12, 19, 12, 0, 0)


def test_retry_schedule_is_1_5_15_60_minutes_then_every_6_hours():
	assert [rt.delay_after(n) for n in range(1, 10)] == [timedelta(minutes=m) for m in (1, 5, 15, 60)] + [
		timedelta(hours=6)
	] * 5


def test_the_tenth_failure_makes_the_row_dead_and_the_ninth_does_not():
	assert rt.after_failure(9, NOW) == ("Failed", NOW + timedelta(hours=6))
	assert rt.after_failure(10, NOW) == ("Dead", None)
	assert rt.after_failure(25, NOW) == ("Dead", None)


def test_first_failure_is_retried_in_one_minute():
	assert rt.after_failure(1, NOW) == ("Failed", NOW + timedelta(minutes=1))


def test_zero_failures_is_a_mistake():
	with pytest.raises(ValueError):
		rt.delay_after(0)


def test_cleanup_cutoff_is_90_days():
	assert rt.cleanup_cutoff(NOW) == NOW - timedelta(days=90)
