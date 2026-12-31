# SPDX-License-Identifier: GPL-3.0-only
"""extend_doctype_class pattern and the no-UI-scripts guard (story P1-09, architecture section 4.3).
Run: bench --site <site> run-tests --app sarathi_erp_adapter"""

import frappe
from frappe.tests import IntegrationTestCase

APP = "sarathi_erp_adapter"
MIXIN = f"{APP}.extensions.command_marker.SarathiCommandMarkerMixin"


class TestExtendDoctypeClass(IntegrationTestCase):
	def test_the_reference_mixin_is_registered_for_the_documents_core_drafts_with_a_marker(self):
		registered = frappe.get_hooks("extend_doctype_class", app_name=APP)
		with_marker = {doctype for doctype, mixins in registered.items() if MIXIN in mixins}
		self.assertEqual(with_marker, {"Sales Invoice", "Purchase Order", "Work Order"})

	def test_a_sales_invoice_is_the_erpnext_class_extended_by_the_mixin(self):
		from sarathi_erp_adapter.extensions.command_marker import SarathiCommandMarkerMixin

		doc = frappe.new_doc("Sales Invoice")
		names = [c.__name__ for c in type(doc).__mro__]
		self.assertIn("SarathiCommandMarkerMixin", names)
		self.assertIn("SalesInvoice", names, "the standard controller must stay in the chain")
		self.assertLess(type(doc).__mro__.index(SarathiCommandMarkerMixin), names.index("SalesInvoice"))

	def test_a_core_draft_without_a_command_id_is_refused_and_the_standard_validation_still_runs(self):
		from sarathi_erp_adapter.extensions.command_marker import SarathiCommandMarkerMixin

		calls = []

		class Base:
			def validate(self):
				calls.append("standard")

		class Extended(SarathiCommandMarkerMixin, Base):
			def __init__(self, **values):
				self.values = values

			def get(self, key):
				return self.values.get(key)

		Extended(sarathi_created_by_core=0).validate()
		Extended(sarathi_created_by_core=1, sarathi_command_id="cmd-1").validate()
		self.assertEqual(calls, ["standard", "standard"])
		with self.assertRaises(frappe.ValidationError):
			Extended(sarathi_created_by_core=1, sarathi_command_id="").validate()
		self.assertEqual(
			calls, ["standard", "standard", "standard"], "the base validation runs before the new rule"
		)


class TestNoUiScriptsGuard(IntegrationTestCase):
	def test_a_clean_site_passes(self):
		from sarathi_erp_adapter import guards

		self.assertEqual(guards.find_ui_scripts(), [])
		guards.check_no_ui_scripts()

	def test_a_server_script_is_found_and_fails_the_check(self):
		from sarathi_erp_adapter import guards

		script = frappe.get_doc(
			{
				"doctype": "Server Script",
				"name": "Sarathi Test Planted Script",
				"script_type": "DocType Event",
				"reference_doctype": "ToDo",
				"doctype_event": "Before Save",
				"script": "pass",
			}
		).insert()
		self.assertIn(("Server Script", script.name), guards.find_ui_scripts())
		with self.assertRaises(frappe.ValidationError) as caught:
			guards.check_no_ui_scripts()
		self.assertIn(script.name, str(caught.exception))

	def test_a_client_script_is_found_and_fails_the_check(self):
		from sarathi_erp_adapter import guards

		script = frappe.get_doc(
			{
				"doctype": "Client Script",
				"name": "Sarathi Test Planted Client Script",
				"dt": "ToDo",
				"script": "// x",
				"enabled": 0,
			}
		).insert()
		self.assertIn(("Client Script", script.name), guards.find_ui_scripts())
		with self.assertRaises(frappe.ValidationError):
			guards.check_no_ui_scripts()

	def test_the_report_names_every_script_and_says_what_to_do(self):
		from sarathi_erp_adapter import guards

		report = guards.report([("Server Script", "A"), ("Client Script", "B")])
		self.assertIn("Server Script 'A'", report)
		self.assertIn("Client Script 'B'", report)
		self.assertIn("2", report)
		self.assertEqual(guards.report([]), "")

	def test_there_is_a_bench_command_for_the_check(self):
		from sarathi_erp_adapter import commands

		self.assertEqual(
			[c.name for c in commands.commands], ["sarathi-check-ui-scripts", "sarathi-sanitize-staging"]
		)
