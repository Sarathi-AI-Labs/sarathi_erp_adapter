# SPDX-License-Identifier: GPL-3.0-only
"""Translators: a DocType's data into the Sarathi contract vocabulary (story P4-07, architecture sections 3.3 and 6.3).

Core never sees raw DocType JSON (section 3.3 rule 4), so every outbox payload goes through here. A translator is a pure
function of the document's `as_dict()` data: it imports nothing from Frappe, so it is tested without a bench, against the
JSON Schemas of sarathi-contracts (`tests/test_translators.py`). Money and quantities are strings, never floats. Tax and
identity numbers are never copied: Party carries only a code and a name (section 7.3).

Contract v1 defines only the invoice events. `stock_entry.submitted` and `work_order.updated` have no contract schema yet
(contracts change only by new versions): their translators send a minimal reference and are replaced when a contract
version defines them.
"""

from decimal import Decimal, InvalidOperation

SIX_PLACES = Decimal("0.000001")

# ERPNext Sales/Purchase Invoice `status` -> contract InvoiceSummary.status. Anything else of a submitted invoice is "submitted".
_STATUS = {"Paid": "paid", "Partly Paid": "partly_paid", "Overdue": "overdue", "Cancelled": "cancelled"}


class TranslationError(ValueError):
	"""The document cannot be expressed in the contract (a required value is missing or malformed)."""


def decimal(value, field: str = "value") -> str:
	"""A contract Decimal: a plain string of at most 18 integer digits and 6 decimals, no exponent, no float noise."""
	if value is None or value == "":
		value = 0
	try:
		d = Decimal(str(value)).quantize(SIX_PLACES)
	except (InvalidOperation, ValueError) as exc:
		raise TranslationError(f"{field}: {value!r} is not a number") from exc
	text = format(d, "f")
	if "." in text:
		text = text.rstrip("0").rstrip(".")
	if text in ("", "-0"):
		text = "0"
	if len(text.lstrip("-").split(".")[0]) > 18:
		raise TranslationError(f"{field}: {value!r} has more than 18 integer digits")
	return text


def day(value, field: str = "date") -> str:
	text = str(value or "")[:10]
	if len(text) != 10 or text[4] != "-" or text[7] != "-":
		raise TranslationError(f"{field}: {value!r} is not a date")
	return text


def _need(data: dict, key: str):
	value = data.get(key)
	if value in (None, ""):
		raise TranslationError(f"{key} is missing")
	return value


def invoice_summary(data: dict, cancelled: bool = False) -> dict:
	"""contract InvoiceSummary from a Sales Invoice or Purchase Invoice."""
	kind = {"Sales Invoice": "sales", "Purchase Invoice": "purchase"}.get(data.get("doctype"))
	if kind is None:
		raise TranslationError(f"{data.get('doctype')!r} is not an invoice")
	sales = kind == "sales"
	party_code = _need(data, "customer" if sales else "supplier")
	party_name = data.get("customer_name" if sales else "supplier_name") or party_code
	lines = [{
		"item_code": _need(row, "item_code"), "item_name": row.get("item_name") or row["item_code"],
		"quantity": decimal(row.get("qty"), "qty"), "unit": row.get("uom") or row.get("stock_uom") or "Nos",
		"rate": decimal(row.get("rate"), "rate"), "amount": decimal(row.get("amount"), "amount"),
	} for row in data.get("items") or []]
	if not lines:
		raise TranslationError("an invoice needs at least one line")
	out = {
		"invoice_number": _need(data, "name"), "kind": kind, "party": {"code": party_code, "name": party_name},
		"posting_date": day(_need(data, "posting_date"), "posting_date"),
		"currency": _need(data, "currency"),
		"net_total": decimal(data.get("net_total"), "net_total"),
		"tax_total": decimal(data.get("total_taxes_and_charges"), "tax_total"),
		"grand_total": decimal(data.get("grand_total"), "grand_total"),
		"outstanding_amount": decimal(data.get("outstanding_amount"), "outstanding_amount"),
		"status": "cancelled" if cancelled else _STATUS.get(data.get("status"), "submitted"),
		"is_return": bool(data.get("is_return")), "lines": lines,
	}
	if data.get("due_date"):
		out["due_date"] = day(data["due_date"], "due_date")
	if data.get("place_of_supply"):
		out["place_of_supply"] = str(data["place_of_supply"])[:100]
	return out


def _reference(data: dict, **extra) -> dict:
	return {"doctype": data.get("doctype"), "name": _need(data, "name"), "modified": str(data.get("modified") or ""), **extra}


def stock_entry_reference(data: dict) -> dict:
	return _reference(data, purpose=data.get("purpose") or data.get("stock_entry_type"))


def work_order_reference(data: dict) -> dict:
	return _reference(data, item=data.get("production_item"), status=data.get("status"), quantity=decimal(data.get("qty"), "qty"))


TRANSLATORS = {
	"invoice.submitted": invoice_summary,
	"invoice.cancelled": lambda data: invoice_summary(data, cancelled=True),
	"stock_entry.submitted": stock_entry_reference,
	"work_order.updated": work_order_reference,
}


def translate(event_type: str, data: dict) -> dict:
	try:
		fn = TRANSLATORS[event_type]
	except KeyError:
		raise TranslationError(f"no translator for event type {event_type!r}") from None
	return fn(data)
