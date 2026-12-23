# SPDX-License-Identifier: GPL-3.0-only
"""The audit trail of the books cannot be switched off (India: Companies (Accounts) Rules, 2014, rule 3(1), from 1 April 2023).

Accounting software used by an Indian company must keep an edit log of every change to the books of account, with the date, and must
not let the log be disabled. ERPNext keeps that log as `Version` rows when a DocType's `track_changes` is on. By default a System
Manager can turn it off (Customize Form) or delete the log. This module:

* `apply()` (every install and migrate) switches `track_changes` on for each protected DocType;
* `refuse_property_change` / `refuse_property_delete` stop a Property Setter that turns it off, or the removal of the setter that keeps it on;
* `refuse_version_delete` stops a change log row of a protected DocType from being deleted.

`frappe.flags.allow_audit_trail_cleanup` is for one operator-run tool only (the staging sanitizer works on a copy and uses SQL).
This is engineering's reading of the rule, not legal advice; the lawyer confirms it (P2-20 checklist).
"""

import frappe

# Books of account and the stock and sales/purchase documents that feed them.
PROTECTED = (
	"Account",
	"Journal Entry",
	"Payment Entry",
	"Sales Invoice",
	"Purchase Invoice",
	"POS Invoice",
	"Sales Order",
	"Purchase Order",
	"Delivery Note",
	"Purchase Receipt",
	"Stock Entry",
	"Stock Reconciliation",
	"Landed Cost Voucher",
	"Period Closing Voucher",
	"Exchange Rate Revaluation",
	"Invoice Discounting",
	"Dunning",
	"Bank Transaction",
)
PROPERTY = "track_changes"


def _protected(doctype: str) -> bool:
	return doctype in PROTECTED


def apply() -> None:
	"""Idempotent: make sure every protected DocType records its changes."""
	changed = False
	for doctype in PROTECTED:
		if not frappe.db.exists("DocType", doctype):
			continue
		if not frappe.get_meta(doctype).track_changes:
			frappe.make_property_setter(
				{
					"doctype": doctype,
					"doctype_or_field": "DocType",
					"property": PROPERTY,
					"value": "1",
					"property_type": "Check",
				},
				validate_fields_for_doctype=False,
			)
			changed = True
	if changed:
		frappe.clear_cache()


def _turns_it_off(doc) -> bool:
	return (
		doc.property == PROPERTY
		and doc.doctype_or_field == "DocType"
		and _protected(doc.doc_type)
		and str(doc.value) not in ("1", "True", "true")
	)


def refuse_property_change(doc, method=None) -> None:
	if _turns_it_off(doc):
		frappe.throw(
			f"The audit trail of {doc.doc_type} cannot be switched off: the Companies (Accounts) Rules, 2014 require an edit log of the books of account.",
			title="Audit trail is mandatory",
		)


def refuse_property_delete(doc, method=None) -> None:
	if (
		doc.property == PROPERTY
		and doc.doctype_or_field == "DocType"
		and _protected(doc.doc_type)
		and not frappe.flags.allow_audit_trail_cleanup
	):
		frappe.throw(
			f"The setting that keeps the audit trail of {doc.doc_type} on cannot be removed.",
			title="Audit trail is mandatory",
		)


def refuse_version_delete(doc, method=None) -> None:
	if _protected(doc.ref_doctype or "") and not frappe.flags.allow_audit_trail_cleanup:
		frappe.throw(
			f"Change history of {doc.ref_doctype} cannot be deleted: it is the audit trail of the books of account.",
			title="Audit trail is mandatory",
		)
