# SPDX-License-Identifier: GPL-3.0-only
"""Custom Fields defined in Python (story P1-08, architecture section 4.3): present after install, restored by migrate,
and running the setup again changes nothing. Run: bench --site <site> run-tests --app sarathi_erp_adapter"""

import frappe
from frappe.tests import IntegrationTestCase

# The documents Sarathi Core can create as drafts (architecture section 5.4): money, stock and tax.
DOCTYPES = (
	"Sales Invoice",
	"Purchase Invoice",
	"Purchase Order",
	"Journal Entry",
	"Payment Entry",
	"Stock Entry",
	"Work Order",
)
FIELDS = ("sarathi_section", "sarathi_created_by_core", "sarathi_command_id")


def rows():
	"""Every Sarathi Custom Field as comparable dicts, without the audit columns."""
	out = frappe.get_all(
		"Custom Field",
		filters={"fieldname": ["like", "sarathi%"], "dt": ["in", list(DOCTYPES)]},
		fields=["*"],
		order_by="name",
	)
	return [
		{k: v for k, v in r.items() if k not in ("modified", "creation", "modified_by", "owner", "idx")}
		for r in out
	]


def stamps():
	return dict(
		frappe.get_all(
			"Custom Field",
			filters={"fieldname": ["like", "sarathi%"], "dt": ["in", list(DOCTYPES)]},
			fields=["name", "modified"],
			as_list=True,
		)
	)


class TestCustomFields(IntegrationTestCase):
	def setUp(self):
		from sarathi_erp_adapter import custom_fields

		custom_fields.apply()

	def test_the_fields_exist_on_every_document_core_can_draft(self):
		for doctype in DOCTYPES:
			meta = frappe.get_meta(doctype)
			for fieldname in FIELDS:
				self.assertTrue(meta.has_field(fieldname), f"{doctype}.{fieldname}")

	def test_only_sarathi_prefixed_fields_are_defined_in_code(self):
		from sarathi_erp_adapter import custom_fields

		self.assertEqual(set(custom_fields.CUSTOM_FIELDS), set(DOCTYPES))
		for doctype, fields in custom_fields.CUSTOM_FIELDS.items():
			for df in fields:
				self.assertTrue(df["fieldname"].startswith("sarathi_"), (doctype, df["fieldname"]))

	def test_the_marker_fields_are_read_only_hidden_from_print_and_not_copied(self):
		for doctype in DOCTYPES:
			for fieldname in ("sarathi_created_by_core", "sarathi_command_id"):
				df = frappe.get_meta(doctype).get_field(fieldname)
				self.assertEqual(
					(df.read_only, df.print_hide, df.no_copy), (1, 1, 1), f"{doctype}.{fieldname}"
				)

	def test_applying_twice_changes_nothing(self):
		from sarathi_erp_adapter import custom_fields

		before_rows, before_stamps = rows(), stamps()
		custom_fields.apply()
		custom_fields.apply()
		self.assertEqual(rows(), before_rows)
		self.assertEqual(stamps(), before_stamps)
		self.assertEqual(len(before_rows), len(DOCTYPES) * len(FIELDS))

	def test_migrate_restores_a_deleted_field_and_a_changed_one(self):
		from sarathi_erp_adapter import install

		frappe.delete_doc("Custom Field", "Stock Entry-sarathi_command_id", force=True)
		frappe.db.set_value("Custom Field", "Journal Entry-sarathi_created_by_core", "read_only", 0)
		install.after_migrate()
		self.assertTrue(frappe.get_meta("Stock Entry").has_field("sarathi_command_id"))
		self.assertEqual(
			frappe.db.get_value("Custom Field", "Journal Entry-sarathi_created_by_core", "read_only"), 1
		)

	def test_a_fresh_site_and_a_migrated_site_have_the_same_configuration(self):
		from sarathi_erp_adapter import install

		fresh = rows()
		install.after_migrate()
		self.assertEqual(rows(), fresh)

	def test_install_hooks_run_the_custom_fields_setup(self):
		from sarathi_erp_adapter import install

		for entry in (install.after_install, install.after_migrate):
			frappe.delete_doc("Custom Field", "Payment Entry-sarathi_command_id", force=True)
			entry()
			self.assertTrue(
				frappe.db.exists("Custom Field", "Payment Entry-sarathi_command_id"), entry.__name__
			)
