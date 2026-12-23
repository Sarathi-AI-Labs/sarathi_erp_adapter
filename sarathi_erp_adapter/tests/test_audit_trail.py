# SPDX-License-Identifier: GPL-3.0-only
"""Story P7-02 on a bench: the audit trail of the books cannot be disabled (Companies (Accounts) Rules 2014, rule 3(1)).
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_audit_trail"""

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import audit_trail


def setter(doctype, value, name=None):
	return frappe.get_doc(
		{
			"doctype": "Property Setter",
			"doc_type": doctype,
			"doctype_or_field": "DocType",
			"property": "track_changes",
			"value": value,
			"property_type": "Check",
		}
	)


class TestAuditTrail(IntegrationTestCase):
	def test_every_protected_doctype_records_changes_after_apply(self):
		audit_trail.apply()
		for doctype in audit_trail.PROTECTED:
			if frappe.db.exists("DocType", doctype):
				self.assertTrue(frappe.get_meta(doctype).track_changes, doctype)

	def test_apply_switches_it_back_on_and_changes_nothing_when_it_is_already_on(self):
		frappe.db.sql("update `tabDocType` set track_changes = 0 where name = 'Dunning'")
		frappe.db.delete("Property Setter", {"doc_type": "Dunning", "property": "track_changes"})
		frappe.clear_cache(doctype="Dunning")
		self.assertFalse(frappe.get_meta("Dunning").track_changes)
		audit_trail.apply()
		self.assertTrue(frappe.get_meta("Dunning").track_changes)
		audit_trail.apply()  # idempotent
		self.assertEqual(
			frappe.db.count("Property Setter", {"doc_type": "Dunning", "property": "track_changes"}), 1
		)

	def test_a_property_setter_that_turns_it_off_is_refused(self):
		with self.assertRaises(frappe.ValidationError) as caught:
			setter("Sales Invoice", "0").insert(ignore_permissions=True)
		self.assertIn("audit trail", str(caught.exception).lower())
		self.assertTrue(frappe.get_meta("Sales Invoice").track_changes)

	def test_the_setter_that_keeps_it_on_cannot_be_removed(self):
		audit_trail.apply()
		name = frappe.db.get_value(
			"Property Setter", {"doc_type": "Journal Entry", "property": "track_changes"}
		)
		self.assertTrue(name)
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc("Property Setter", name, ignore_permissions=True, force=True)
		self.assertTrue(frappe.db.exists("Property Setter", name))

	def test_a_doctype_outside_the_books_may_still_be_customised(self):
		doc = setter("ToDo", "0")
		doc.insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "Property Setter", doc.name, force=True, ignore_permissions=True)

	def test_change_history_of_the_books_cannot_be_deleted_but_other_history_can(self):
		books = frappe.get_doc(
			{"doctype": "Version", "ref_doctype": "Sales Invoice", "docname": "SINV-X", "data": "{}"}
		).insert(ignore_permissions=True)
		other = frappe.get_doc(
			{"doctype": "Version", "ref_doctype": "ToDo", "docname": "TD-X", "data": "{}"}
		).insert(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc("Version", books.name, ignore_permissions=True, force=True)
		frappe.delete_doc("Version", other.name, ignore_permissions=True, force=True)
		self.assertFalse(frappe.db.exists("Version", other.name))
		frappe.flags.allow_audit_trail_cleanup = True  # the one operator tool
		try:
			frappe.delete_doc("Version", books.name, ignore_permissions=True, force=True)
		finally:
			frappe.flags.allow_audit_trail_cleanup = False
		self.assertFalse(frappe.db.exists("Version", books.name))
