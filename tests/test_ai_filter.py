# SPDX-License-Identifier: GPL-3.0-only
"""Story P5-03: each sensitive type is removed, ordinary text is kept. Pure."""

import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
	"ai_filter", Path(__file__).resolve().parents[1] / "sarathi_erp_adapter" / "ai_filter.py"
)
af = importlib.util.module_from_spec(spec)
spec.loader.exec_module(af)

CARD = "4111 1111 1111 1111"


def make_valid_aadhaar():
	base = "23456789012"
	for d in "0123456789":
		if af.verhoeff_valid(base + d):
			return base + d
	raise AssertionError


def test_the_test_numbers_are_valid_where_validity_matters():
	assert af.luhn_valid("4111111111111111") and not af.luhn_valid("4111111111111112")
	good = make_valid_aadhaar()
	bad = good[:-1] + str((int(good[-1]) + 1) % 10)
	assert af.verhoeff_valid(good) and not af.verhoeff_valid(bad)


@pytest.mark.parametrize(
	"text,gone",
	[
		("PAN is ABCPE1234F for Acme", "ABCPE1234F"),
		("GSTIN 27ABCPE1234F1Z5 registered", "27ABCPE1234F1Z5"),
		("IFSC HDFC0001234, branch Pune", "HDFC0001234"),
		("pay to a/c no 50100012345678 today", "50100012345678"),
		("Account number: 1234 5678 9012 3456", "1234 5678 9012 3456"),
		(f"my card {CARD} expires", CARD),
	],
)
def test_each_sensitive_pattern_in_free_text_is_removed(text, gone):
	clean, report = af.for_ai({"note": text})
	assert gone not in json.dumps(clean) and af.REMOVED in clean["note"] and report


def test_a_valid_aadhaar_is_removed_wherever_it_is_written():
	a = make_valid_aadhaar()
	for form in (a, f"{a[:4]} {a[4:8]} {a[8:]}", f"{a[:4]}-{a[4:8]}-{a[8:]}"):
		clean, report = af.for_ai(f"customer id {form}.")
		assert a[:4] not in clean and report == {"aadhaar": 1}, form


def test_ordinary_numbers_and_text_are_kept():
	text = "Invoice SINV-2026-00042 for 100 Nos of Steel bracket at 100.00, total 11800.00 on 2026-12-18, order 123456789012."
	clean, report = af.for_ai(
		{"summary": text, "lines": [{"item_code": "ITM-100", "qty": 100, "amount": "10000.00"}]}
	)
	assert clean["summary"] == text and report == {} and clean["lines"][0]["amount"] == "10000.00"


@pytest.mark.parametrize(
	"key",
	[
		"salary",
		"Gross Pay",
		"net_pay",
		"ctc",
		"bank_account_no",
		"account_number",
		"iban",
		"ifsc_code",
		"pan",
		"PAN_number",
		"aadhaar_number",
		"aadhar",
		"gstin",
		"customer_gstin",
		"passport_no",
		"api_key",
		"password",
		"auth_token",
		"upi_id",
		"card_number",
		"cvv",
		"ssn",
		"voter_id",
		"basic_pay",
	],
)
def test_sensitive_field_names_lose_their_value_whatever_it_looks_like(key):
	clean, report = af.for_ai({key: "anything at all", "name": "Acme Traders"})
	assert clean[key] == af.REMOVED and clean["name"] == "Acme Traders" and report == {f"field:{key}": 1}


@pytest.mark.parametrize(
	"key", ["company", "company_name", "panel", "expand", "item_name", "party", "quantity", "currency"]
)
def test_look_alike_field_names_are_not_removed(key):
	assert af.for_ai({key: "x"})[0] == {key: "x"}


def test_it_works_through_nested_data_and_does_not_change_the_input():
	original = {
		"a": [{"employee": {"salary": 90000, "name": "Ravi"}, "note": "PAN ABCPE1234F"}],
		"ok": True,
		"n": None,
		"x": 1.5,
	}
	snapshot = json.dumps(original)
	clean, report = af.for_ai(original)
	assert json.dumps(original) == snapshot
	assert clean["a"][0]["employee"] == {
		"salary": af.REMOVED,
		"name": "Ravi",
	} and "ABCPE1234F" not in json.dumps(clean)
	assert (
		clean["ok"] is True
		and clean["n"] is None
		and clean["x"] == 1.5
		and report == {"field:salary": 1, "pan": 1}
	)


def test_the_report_never_contains_a_removed_value():
	_, report = af.for_ai({"pan": "ABCPE1234F", "t": "GST 27ABCPE1234F1Z5"})
	assert "ABCPE1234F" not in json.dumps(report) and "27ABCPE" not in json.dumps(report)


def test_data_that_is_not_plain_json_is_refused():
	import datetime

	for bad in (datetime.date(2026, 1, 1), {"k": object()}, {1, 2}):
		with pytest.raises(TypeError):
			af.for_ai(bad)
