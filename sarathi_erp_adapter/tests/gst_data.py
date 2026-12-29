# SPDX-License-Identifier: GPL-3.0-only
"""GST test data for the print format tests (story P1-14). Each call creates its own records; the test rolls them back.

The company GSTIN is a test value from India Compliance's own tests (state 05, Uttarakhand). Customer GSTINs are built
with a valid check digit by `gstin()`.
"""

import frappe
from frappe.utils import add_days, nowdate

COMPANY_GSTIN = "05AAACG2140A1ZL"
COMPANY_STATE = "Uttarakhand"
OTHER_STATE = ("27", "Maharashtra")
HSN = "85044090"
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin(state_code: str, pan: str = "AABCS1429B", entity: str = "1") -> str:
	"""A GSTIN with a correct check digit (the published GSTIN checksum)."""
	body = f"{state_code}{pan}{entity}Z"
	total = 0
	for i, char in enumerate(body):
		product = _CHARS.index(char) * (2 if i % 2 else 1)
		total += product // 36 + product % 36
	return body + _CHARS[(36 - total % 36) % 36]


def company() -> str:
	# the oldest Indian company is the standing dev company; other tests and checks leave small ones behind, and "any Indian company" picked them
	return frappe.db.get_value("Company", {"country": "India"}, "name", order_by="creation asc")


def _address(title, link_doctype, link_name, gstin_value, state, is_company=False):
	return frappe.get_doc(
		{
			"doctype": "Address",
			"address_title": title,
			"address_type": "Billing",
			"address_line1": f"1 {title} Road",
			"city": "Dehradun" if state == COMPANY_STATE else "Mumbai",
			"state": state,
			"pincode": "248001" if state == COMPANY_STATE else "400001",
			"country": "India",
			"gstin": gstin_value or "",
			"is_your_company_address": int(is_company),
			"links": [{"link_doctype": link_doctype, "link_name": link_name}],
		}
	).insert(ignore_permissions=True)


def company_address() -> str:
	name = company()
	existing = frappe.db.get_value("Address", {"gstin": COMPANY_GSTIN, "is_your_company_address": 1}, "name")
	return (
		existing
		or _address(f"{name} Office", "Company", name, COMPANY_GSTIN, COMPANY_STATE, is_company=True).name
	)


def customer(registered: bool = True, intra_state: bool = True):
	suffix = frappe.generate_hash(length=6)
	doc = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": f"Sarathi Test Customer {suffix}",
			"customer_type": "Company",
			"gst_category": "Registered Regular" if registered else "Unregistered",
		}
	).insert(ignore_permissions=True)
	state_code, state = ("05", COMPANY_STATE) if intra_state else OTHER_STATE
	value = gstin(state_code) if registered else None
	address = _address(doc.customer_name, "Customer", doc.name, value, state)
	return doc, address


def item() -> str:
	code = "Sarathi Test Transformer"
	if not frappe.db.exists("Item", code):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				"stock_uom": "Nos",
				"is_stock_item": 0,
				"gst_hsn_code": HSN,
			}
		).insert(ignore_permissions=True)
	return code


def make_invoice(intra_state=True, registered=True, lines=1, reverse_charge=False):
	cust, address = customer(registered, intra_state)
	abbr = frappe.db.get_value("Company", company(), "abbr")
	template = "Output GST {}{}-state - {}".format(
		"RCM " if reverse_charge else "", "In" if intra_state else "Out", abbr
	)
	code = item()
	doc = frappe.get_doc(
		{
			"doctype": "Sales Invoice",
			"company": company(),
			"customer": cust.name,
			"customer_address": address.name,
			"company_address": company_address(),
			"posting_date": nowdate(),
			"due_date": add_days(nowdate(), 30),
			"is_reverse_charge": int(reverse_charge),
			"taxes_and_charges": template,
			"items": [
				{"item_code": code, "qty": 2 + i, "rate": 1000 + i, "gst_hsn_code": HSN} for i in range(lines)
			],
		}
	)
	doc.append_taxes_from_master()
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc


def make_credit_note(invoice):
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

	note = make_sales_return(invoice.name)
	note.insert(ignore_permissions=True)
	note.submit()
	return note
