# SPDX-License-Identifier: GPL-3.0-only
"""One customer's own changes from one file (P10-06). Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_customer_file"""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import customer_file as cf
from sarathi_erp_adapter import install

FILE = {
	"customer": "P10 Foods",
	"fields": [
		{
			"doctype": "Customer",
			"name": "cust_route",
			"label": "Delivery Route",
			"type": "Select",
			"options": "North\nSouth",
			"after": "customer_group",
		}
	],
	"settings": [{"doctype": "Customer", "field": "territory", "label": "Area", "required": True}],
	"approvals": [
		{
			"name": "Quotation Approval",
			"doctype": "Quotation",
			"states": [
				{"name": "P10 Draft", "role": "Sales User"},
				{"name": "P10 Approved", "role": "Sales Manager", "submitted": True},
			],
			"steps": [
				{"from": "P10 Draft", "action": "P10 Approve", "to": "P10 Approved", "role": "Sales Manager"}
			],
		}
	],
	"print_formats": [
		{"name": "Route Slip", "doctype": "Customer", "html": "<h1>{{ doc.customer_name }}</h1>"}
	],
	"notifications": [
		{
			"name": "New Customer",
			"doctype": "Customer",
			"event": "New",
			"roles": ["Sales Manager"],
			"subject": "New customer {{ doc.name }}",
			"message": "Please check.",
		}
	],
	"cards": [{"name": "North Customers", "doctype": "Customer", "filters": [["cust_route", "=", "North"]]}],
	"charts": [{"name": "Customers by Route", "doctype": "Customer", "group": "cust_route"}],
	"pages": [
		{
			"name": "Routes",
			"roles": ["Sales User"],
			"cards": ["North Customers"],
			"charts": ["Customers by Route"],
		}
	],
}


def changed(section: str, **values) -> dict:
	data = copy.deepcopy(FILE)
	data[section][0].update(values)
	return data


def without(*sections: str) -> dict:
	return {key: value for key, value in copy.deepcopy(FILE).items() if key not in sections}


class TestCustomerFile(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")

	@classmethod
	def tearDownClass(cls):
		# a new field changes the table, so the database cannot take it back by itself
		frappe.db.rollback()
		cf.apply({"customer": "P10 Foods"})
		for doctype, records in cf._records(FILE).items():
			for name in records:
				if frappe.db.exists(doctype, name):
					frappe.db.delete(doctype, {"name": name})
		for name in frappe.get_all("Custom Field", {"fieldname": ("like", "cust_%")}, pluck="name"):
			frappe.db.delete("Custom Field", {"name": name})
		frappe.db.delete("Property Setter", {"doc_type": "Customer", "field_name": "territory"})
		frappe.db.delete("Singles", {"doctype": cf.DOCTYPE})
		frappe.db.commit()
		frappe.clear_cache()
		super().tearDownClass()

	def test_the_file_is_right_and_checking_changes_nothing(self):
		self.assertEqual(cf.check(FILE), [])
		self.assertTrue(all(line.startswith("add") for line in cf.changes(without())) or cf._stored())
		self.assertFalse(frappe.db.exists("Workflow", "P10 Foods No Such"))

	def test_apply_twice_then_take_things_out_then_undo(self):
		cf.apply(FILE)
		meta = frappe.get_meta("Customer")
		self.assertEqual(meta.get_field("cust_route").label, "Delivery Route")
		self.assertEqual((meta.get_field("territory").label, meta.get_field("territory").reqd), ("Area", 1))
		self.assertTrue(frappe.db.get_value("Workflow", "P10 Foods Quotation Approval", "is_active"))
		self.assertEqual(frappe.db.get_value("Workspace", "P10 Foods Routes", "is_hidden"), 0)
		frappe.db.set_value("Customer", {}, "cust_route", "North")

		self.assertEqual(cf.changes(FILE), [])
		self.assertEqual(cf.apply(FILE), [])

		rest = {
			"customer": "P10 Foods",
			"settings": [{"doctype": "Customer", "field": "territory", "label": "Zone"}],
		}
		lines = cf.changes(rest)
		self.assertIn("hide    field Customer.cust_route", lines)
		self.assertIn("change  setting Customer.territory", lines)
		cf.apply(rest)
		meta = frappe.get_meta("Customer")
		self.assertEqual(meta.get_field("cust_route").hidden, 1)
		self.assertEqual((meta.get_field("territory").label, meta.get_field("territory").reqd), ("Zone", 0))
		self.assertFalse(frappe.db.get_value("Workflow", "P10 Foods Quotation Approval", "is_active"))
		self.assertEqual(frappe.db.get_value("Workspace", "P10 Foods Routes", "is_hidden"), 1)
		self.assertFalse(frappe.db.get_value("Notification", "P10 Foods New Customer", "enabled"))
		if frappe.db.count("Customer"):
			self.assertTrue(
				frappe.db.exists("Customer", {"cust_route": "North"}), "a hidden field keeps its data"
			)

		cf.undo()
		self.assertEqual(frappe.get_meta("Customer").get_field("cust_route").hidden, 0)
		self.assertTrue(frappe.db.get_value("Workflow", "P10 Foods Quotation Approval", "is_active"))

	def test_a_failure_halfway_leaves_the_site_as_it_was(self):
		cf.apply(without("approvals"))
		wanted = changed("fields", label="Road")
		real, calls = cf._put, []

		def fails_on_the_page(doctype, name, *args):
			calls.append(doctype)
			if doctype == "Workspace" and calls.count("Workspace") == 1:
				raise RuntimeError("the lights went out")
			return real(doctype, name, *args)

		with patch.object(cf, "_put", fails_on_the_page):
			self.assertRaisesRegex(RuntimeError, "lights", cf.apply, wanted)
		self.assertEqual(frappe.get_meta("Customer").get_field("cust_route").label, "Delivery Route")
		self.assertEqual(cf._stored(), without("approvals"))
		self.assertFalse(
			frappe.db.get_value("Workflow", "P10 Foods Quotation Approval", "is_active"),
			"the approval of the file that failed must not stay",
		)

	def by_hand(self, value: str) -> None:
		frappe.db.delete("Property Setter", {"doc_type": "Customer", "field_name": "territory"})
		make_property_setter("Customer", "territory", "label", value, "Data", is_system_generated=False)

	def label(self) -> str:
		return frappe.get_meta("Customer").get_field("territory").label

	def test_what_was_set_by_hand_comes_back_when_the_setting_goes(self):
		cf.apply({"customer": "P10 Foods"})
		self.by_hand("Zone by hand")
		cf.apply(without("approvals"))
		self.assertEqual(self.label(), "Area")
		cf.apply({"customer": "P10 Foods"})
		self.assertEqual(self.label(), "Zone by hand")
		self.assertEqual(frappe.get_meta("Customer").get_field("territory").reqd, 0)

	def test_a_first_file_that_fails_leaves_what_was_set_by_hand(self):
		cf.apply({"customer": "P10 Foods"})
		self.by_hand("Zone by hand")
		real, broken = cf._put, []

		def fails_once(doctype, name, *args):
			if doctype == "Workspace" and not broken:
				broken.append(1)
				frappe.db.commit()  # what changing a table does to everything before it
				raise RuntimeError("the lights went out")
			return real(doctype, name, *args)

		with patch.object(cf, "_put", fails_once):
			self.assertRaisesRegex(RuntimeError, "lights", cf.apply, without("approvals"))
		self.assertEqual(self.label(), "Zone by hand")

	def test_the_command_says_whether_the_site_is_as_before(self):
		cf.apply(without("approvals"))
		with TemporaryDirectory() as folder:
			path = Path(folder) / "file.json"
			path.write_text(json.dumps(changed("fields", label="Road")))
			real, calls = cf._write, []

			def fails(times):
				def write(*args):
					calls.append(1)
					if len(calls) <= times:
						raise RuntimeError("the lights went out")
					return real(*args)

				return write

			for times, as_before in ((1, True), (2, False)):
				calls.clear()
				with self.subTest(times=times), patch.object(cf, "_write", fails(times)):
					answer = cf.command("apply", str(path))
					self.assertIn("lights", answer["failed"])
					self.assertEqual(answer["as_before"], as_before)

	def test_values_loops_and_conditions_are_allowed(self):
		for text in (
			"{% for row in doc.items %}{{ loop.index }} {{ row.item_name }} {{ row.get_formatted('amount', doc) }}{% endfor %}",
			"{% if doc.grand_total > 100 and not doc.remarks %}{{ _('Big') }}{% else %}{{ doc.remarks or '-' }}{% endif %}",
			"{% set total = doc.qty * 2 %}{{ total|round(2) }} {{ doc.name|upper }} {{ '}}' }}",
			"<style>.a { color: red }</style><b>{{ doc.get_formatted('posting_date') }}</b>",
		):
			with self.subTest(text=text):
				self.assertIsNone(cf._template_problem(text))

	def test_an_approval_cannot_go_back_from_submitted(self):
		steps = [
			*FILE["approvals"][0]["steps"],
			{"from": "P10 Approved", "action": "P10 Approve", "to": "P10 Draft", "role": "Sales Manager"},
		]
		self.assertIn("submitted", "\n".join(cf.check(changed("approvals", steps=steps))))

	def test_an_update_applies_it_again_and_stops_when_it_no_longer_fits(self):
		cf.apply(without("approvals"))
		row = frappe.db.get_value("Custom Field", {"dt": "Customer", "fieldname": "cust_route"}, "name")
		frappe.db.set_value("Custom Field", row, "label", "Changed by hand")
		install.after_migrate()
		self.assertEqual(frappe.db.get_value("Custom Field", row, "label"), "Delivery Route")
		broken = without("approvals")
		broken["settings"][0]["field"] = "gone_in_the_new_version"
		frappe.db.set_single_value(cf.DOCTYPE, "content", json.dumps(broken))
		self.assertRaisesRegex(frappe.ValidationError, "gone_in_the_new_version", install.after_migrate)

	def test_what_is_refused(self):
		for reason, data, says in (
			("code", {**FILE, "server_scripts": []}, "not allowed"),
			("access rules", {**FILE, "permissions": []}, "not allowed"),
			("a product name", {**FILE, "customer": "Sarathi AI"}, "must not start with Sarathi"),
			("a key nobody knows", changed("fields", permlevel=1), "'permlevel' is not allowed"),
			("a formula in a field", changed("fields", type="Code"), "is not allowed"),
			("a name of ours", changed("fields", name="sarathi_route"), "must start with 'cust_'"),
			("a field of people", changed("fields", doctype="User"), "belongs to the system"),
			("a field nowhere", changed("fields", after="no_such"), "no field 'no_such'"),
			(
				"settings of a role",
				changed("settings", doctype="Role", field="disabled"),
				"belongs to the system",
			),
			("a tax field", changed("settings", field="tax_category"), "belongs to the books"),
			("the GST number", changed("settings", field="gstin"), "belongs to the books"),
			(
				"hiding what is needed",
				{
					"customer": "P10 Foods",
					"settings": [{"doctype": "Customer", "field": "customer_name", "hidden": True}],
				},
				"the product needs this field",
			),
			(
				"a script in a print",
				changed("print_formats", html="<script>x()</script>"),
				"scripts are not allowed",
			),
			(
				"a handler in a print",
				changed("print_formats", html="<b onclick=x()>a</b>"),
				"scripts are not allowed",
			),
			("a database call", changed("print_formats", html="{{ frappe.db.sql('x') }}"), "only values"),
			("a way out", changed("notifications", message="{{ doc.__class__ }}"), "only values"),
			("deleting while printing", changed("print_formats", html="{{ doc.delete() }}"), "only values"),
			(
				"a method kept for later",
				changed("print_formats", html="{% set x = doc.save %}{{ x() }}"),
				"only values",
			),
			(
				"our own word replaced",
				changed("print_formats", html="{% set _ = doc.save %}{{ _() }}"),
				"only values",
			),
			(
				"a mark inside a text",
				changed("print_formats", html="{{ '}}' ~ frappe.db.sql('x') }}"),
				"only values",
			),
			("another mark", changed("print_formats", html="{{ '%}' ~ run_script('x') }}"), "only values"),
			(
				"a filter that reaches in",
				changed("print_formats", html="{{ doc|attr('delete') }}"),
				"only values",
			),
			("another file", changed("print_formats", html="{% include 'x.html' %}"), "only values"),
			("a macro", changed("notifications", subject="{% macro x() %}{% endmacro %}"), "only values"),
			(
				"a tax field of India Compliance",
				{
					"customer": "P10 Foods",
					"settings": [{"doctype": "Sales Invoice", "field": "place_of_supply", "hidden": True}],
				},
				"belongs to another app",
			),
			("the company", changed("fields", doctype="Company", after="abbr"), "belongs to the system"),
			("the message log", changed("fields", doctype="Error Log"), "belongs to the system"),
			("an unknown role", changed("pages", roles=["Nobody"]), "no role 'Nobody'"),
			("a card nobody made", changed("pages", cards=["Missing"]), "no 'Missing' in cards"),
			("figures of people", changed("cards", doctype="User", filters=[]), "belongs to the system"),
			("a wrong filter", changed("cards", filters=[["cust_route", "sounds like", "x"]]), "comparison"),
			("a list as text", changed("cards", filters="[]"), "must be list"),
			("not a file", ["x"], "set of names"),
		):
			with self.subTest(reason=reason):
				self.assertIn(says, "\n".join(cf.check(data)))

	def test_the_approval_a_customer_made_themselves_is_not_replaced(self):
		cf.apply({"customer": "P10 Foods"})
		own = cf._records(FILE)["Workflow"]["P10 Foods Quotation Approval"]
		for name in ("P10 Draft", "P10 Approved"):
			if not frappe.db.exists("Workflow State", name):
				frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": name}).insert()
		if not frappe.db.exists("Workflow Action Master", "P10 Approve"):
			frappe.get_doc(
				{"doctype": "Workflow Action Master", "workflow_action_name": "P10 Approve"}
			).insert()
		frappe.get_doc({"doctype": "Workflow", "workflow_name": "Our own approval", **own}).insert()
		self.assertIn("Our own approval", "\n".join(cf.check(FILE)))
		frappe.delete_doc("Workflow", "Our own approval")
