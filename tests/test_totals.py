# SPDX-License-Identifier: GPL-3.0-only
"""Stories P4-06 and P4-08: the reconciliation arithmetic, pure."""

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
	"totals", Path(__file__).resolve().parents[1] / "sarathi_erp_adapter" / "totals.py"
)
tt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tt)


def test_identical_totals_are_clean_even_when_written_differently():
	assert (
		tt.differences(
			{"invoice": {"count": 3, "total": "300.10"}}, {"invoice": {"count": 3, "total": "300.100000"}}
		)
		== []
	)
	assert tt.differences({}, {}) == []


def test_one_missing_document_is_reported_as_exactly_that_difference():
	erp = {"invoice": {"count": 5, "total": "500"}}
	core = {"invoice": {"count": 4, "total": "400"}}
	assert tt.differences(erp, core) == ["invoice: count ERP 5, Core 4", "invoice: total ERP 500, Core 400"]


def test_a_type_only_one_side_has_is_a_difference():
	assert tt.differences({"invoice": {"count": 1, "total": "5"}}, {}) == [
		"invoice: count ERP 1, Core 0",
		"invoice: total ERP 5, Core 0",
	]
	assert tt.differences({}, {"stock_entry": {"count": 2, "total": "0"}}) == [
		"stock_entry: count ERP 0, Core 2"
	]


def test_a_total_that_differs_by_a_cent_is_a_difference_with_equal_counts():
	assert tt.differences({"i": {"count": 1, "total": "10.00"}}, {"i": {"count": 1, "total": "10.01"}}) == [
		"i: total ERP 10.00, Core 10.01"
	]


def test_a_non_numeric_total_is_refused():
	with pytest.raises(ValueError):
		tt.differences({"i": {"count": 1, "total": "abc"}}, {"i": {"count": 1, "total": "1"}})


@pytest.mark.parametrize(
	"given,expected",
	[(None, 200), (0, 200), (-5, 200), (True, 200), ("9", 200), (10, 10), (500, 500), (9999, 500)],
)
def test_page_sizes_are_clamped(given, expected):
	assert tt.clamp_limit(given) == expected


def test_only_doctypes_the_outbox_sends_are_reconciled():
	assert tt.SOURCES == {"invoice": "Sales Invoice"}
