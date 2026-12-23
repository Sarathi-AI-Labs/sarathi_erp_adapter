# SPDX-License-Identifier: GPL-3.0-only
"""Story P4-07: every translator's output validates against the sarathi-contracts JSON Schema. No bench needed.
Set SARATHI_CONTRACTS_SRC to the contracts checkout's `src` (the hub's checks do); without it the schema tests skip."""

import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("translators", ROOT / "sarathi_erp_adapter" / "translators.py")
tr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tr)

SRC = os.environ.get("SARATHI_CONTRACTS_SRC")
SCHEMAS = Path(SRC) / "sarathi_contracts" / "v1" / "schemas" if SRC else None


def validate(schema_name: str, instance: dict):
	if not SCHEMAS or not SCHEMAS.exists():
		pytest.skip("set SARATHI_CONTRACTS_SRC to validate against sarathi-contracts")
	jsonschema = pytest.importorskip("jsonschema")
	from referencing import Registry, Resource

	reg = Registry()
	for f in SCHEMAS.glob("*.json"):
		reg = reg.with_resource(f.name, Resource.from_contents(json.loads(f.read_text())))
	schema = json.loads((SCHEMAS / f"{schema_name}.json").read_text())
	jsonschema.Draft202012Validator(schema, registry=reg, format_checker=jsonschema.FormatChecker()).validate(
		instance
	)


def sinv(**kw):
	d = {
		"doctype": "Sales Invoice",
		"name": "SINV-2026-00042",
		"customer": "CUST-0007",
		"customer_name": "Acme Traders",
		"posting_date": "2026-12-18",
		"due_date": "2027-01-17",
		"currency": "INR",
		"net_total": 10000.0,
		"total_taxes_and_charges": 1800.0,
		"grand_total": 11800.0,
		"outstanding_amount": 11800.0,
		"status": "Unpaid",
		"is_return": 0,
		"place_of_supply": "27-Maharashtra",
		"gstin": "27ABCPE1234F1Z5",
		"customer_gstin": "29AAAAA0000A1Z5",
		"items": [
			{
				"item_code": "ITM-100",
				"item_name": "Steel bracket",
				"qty": 100.0,
				"uom": "Nos",
				"rate": 100.0,
				"amount": 10000.0,
			}
		],
	}
	d.update(kw)
	return d


def test_a_sales_invoice_validates_against_InvoiceSummary():
	out = tr.translate("invoice.submitted", sinv())
	validate("InvoiceSummary", out)
	assert out["kind"] == "sales" and out["grand_total"] == "11800" and out["lines"][0]["quantity"] == "100"
	assert out["party"] == {"code": "CUST-0007", "name": "Acme Traders"}


def test_a_purchase_invoice_validates_and_uses_the_supplier():
	d = sinv(doctype="Purchase Invoice", supplier="SUP-1", supplier_name="Steel Co")
	out = tr.translate("invoice.submitted", d)
	validate("InvoiceSummary", out)
	assert out["kind"] == "purchase" and out["party"]["code"] == "SUP-1"


def test_a_cancelled_event_says_cancelled_and_a_return_is_marked():
	out = tr.translate("invoice.cancelled", sinv(is_return=1, status="Return"))
	validate("InvoiceSummary", out)
	assert out["status"] == "cancelled" and out["is_return"] is True


@pytest.mark.parametrize(
	"erp,contract",
	[
		("Paid", "paid"),
		("Partly Paid", "partly_paid"),
		("Overdue", "overdue"),
		("Unpaid", "submitted"),
		("Return", "submitted"),
		("Credit Note Issued", "submitted"),
	],
)
def test_status_mapping(erp, contract):
	assert tr.translate("invoice.submitted", sinv(status=erp))["status"] == contract


def test_no_tax_or_identity_numbers_and_no_doctype_vocabulary_leave_the_erp():
	text = json.dumps(tr.translate("invoice.submitted", sinv()))
	assert "27ABCPE1234F1Z5" not in text and "29AAAAA0000A1Z5" not in text and "gstin" not in text.lower()
	assert "doctype" not in text and "docstatus" not in text


@pytest.mark.parametrize(
	"value,expected",
	[
		(100, "100"),
		(10000.0, "10000"),
		("1250.50", "1250.5"),
		(0.1 + 0.2, "0.3"),
		(-0.0, "0"),
		(None, "0"),
		("1234.5678915", "1234.567892"),
		(-5.25, "-5.25"),
	],
)
def test_decimals_are_strings_without_float_noise_or_exponents(value, expected):
	assert tr.decimal(value) == expected


def test_a_huge_or_non_numeric_amount_is_refused_not_sent():
	for bad in (10**19, "abc"):
		with pytest.raises(tr.TranslationError):
			tr.decimal(bad)


def test_missing_required_values_stop_the_event():
	for patch in ({"items": []}, {"customer": None}, {"posting_date": ""}, {"currency": None}):
		with pytest.raises(tr.TranslationError):
			tr.translate("invoice.submitted", sinv(**patch))
	with pytest.raises(tr.TranslationError):
		tr.translate("invoice.submitted", {"doctype": "Item", "name": "X"})
	with pytest.raises(tr.TranslationError):
		tr.translate("nope.happened", {})


def test_the_event_envelope_validates_with_a_translated_payload():
	env = {
		"event_id": "00000003-1111-4111-8111-000000000003",
		"event_type": "invoice.submitted",
		"event_version": 1,
		"tenant": "clienta.erp.sarathiailabs.com",
		"aggregate_type": "invoice",
		"aggregate_name": "SINV-2026-00042",
		"aggregate_version": 1,
		"occurred_at": "2026-12-18T10:15:00Z",
		"payload": tr.translate("invoice.submitted", sinv()),
	}
	validate("EventEnvelope", env)


def _envelope(event_type, aggregate_type, name, payload):
	return {
		"event_id": "00000004-1111-4111-8111-000000000004",
		"event_type": event_type,
		"event_version": 1,
		"tenant": "clienta.erp.sarathiailabs.com",
		"aggregate_type": aggregate_type,
		"aggregate_name": name,
		"aggregate_version": 1,
		"occurred_at": "2026-12-18T10:15:00Z",
		"payload": payload,
	}


STOCK_ENTRY = {
	"doctype": "Stock Entry",
	"name": "MAT-STE-1",
	"purpose": "Material Transfer",
	"posting_date": "2026-12-19",
	"work_order": "WO-1",
	"items": [
		{
			"item_code": "ITM-1",
			"qty": 5,
			"uom": "Nos",
			"s_warehouse": "Stores - AC",
			"t_warehouse": "WIP - AC",
		}
	],
}
WORK_ORDER = {
	"doctype": "Work Order",
	"name": "WO-1",
	"production_item": "FG-1",
	"qty": 5,
	"produced_qty": 2,
	"status": "In Process",
	"planned_start_date": "2026-12-20 08:00:00",
}


def test_a_stock_entry_validates_against_StockEntrySummary_and_its_envelope():
	out = tr.translate("stock_entry.submitted", STOCK_ENTRY)
	validate("StockEntrySummary", out)
	validate("EventEnvelope", _envelope("stock_entry.submitted", "stock_entry", "MAT-STE-1", out))
	assert out["lines"] == [
		{
			"item_code": "ITM-1",
			"quantity": "5",
			"unit": "Nos",
			"from_warehouse": "Stores - AC",
			"to_warehouse": "WIP - AC",
		}
	]


def test_a_work_order_validates_against_WorkOrderSummary_and_its_envelope():
	out = tr.translate("work_order.updated", WORK_ORDER)
	validate("WorkOrderSummary", out)
	validate("EventEnvelope", _envelope("work_order.updated", "work_order", "WO-1", out))
	assert (out["status"], out["quantity"], out["produced_quantity"], out["planned_start_date"]) == (
		"in_process",
		"5",
		"2",
		"2026-12-20",
	)


def test_a_stock_entry_without_lines_and_a_work_order_with_an_unknown_status_are_refused():
	with pytest.raises(tr.TranslationError):
		tr.translate("stock_entry.submitted", dict(STOCK_ENTRY, items=[]))
	with pytest.raises(tr.TranslationError):
		tr.translate("work_order.updated", dict(WORK_ORDER, status="Whatever"))
