# SPDX-License-Identifier: GPL-3.0-only
"""Shared dashboards change only through product updates (P10-02). Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_dashboard_lock"""

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter.dashboard_lock import BY_FRAPPE, LOCKED, product_change
from sarathi_erp_adapter.tests.test_dashboard_access import GET, call, person, total

OFFICE, MANAGER = "p10.office@example.com", "p10.manager@example.com"
CHART = {
	"doctype": "Dashboard Chart",
	"chart_type": "Group By",
	"document_type": "Warehouse",
	"group_by_type": "Count",
	"group_by_based_on": "company",
	"type": "Bar",
	"filters_json": "[]",
}
CARD = {"doctype": "Number Card", "type": "Document Type", "document_type": "Warehouse", "function": "Count"}


class TestDashboardLock(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.tag = frappe.generate_hash(length=6)
		person(OFFICE, "Stock User")
		person(MANAGER, "System Manager", "Dashboard Manager", "Stock User")

	def new(self, doctype: str, label: str):
		name = f"P10 {label} {self.tag}"
		if doctype == "Dashboard Chart":
			return frappe.get_doc({**CHART, "chart_name": name})
		if doctype == "Number Card":
			return frappe.get_doc({**CARD, "label": name})
		return frappe.get_doc({"doctype": "Dashboard", "dashboard_name": name})

	def refused(self):
		return self.assertRaisesRegex(frappe.PermissionError, "changed by the Sarathi team")

	def test_nobody_creates_them_from_the_screens(self):
		made = {doctype: frappe.db.count(doctype) for doctype in LOCKED}
		for user in (OFFICE, MANAGER, "Administrator"):
			with self.subTest(user):
				with self.refused():
					call(
						"frappe.desk.doctype.dashboard_chart.dashboard_chart.create_dashboard_chart",
						user,
						args=frappe.as_json({**CHART, "chart_name": f"P10 screen {self.tag}"}),
					)
				with self.refused():
					call(
						"frappe.desk.doctype.number_card.number_card.create_number_card",
						user,
						args=frappe.as_json({**CARD, "label": f"P10 screen {self.tag}"}),
					)
		for doctype in LOCKED:
			with self.subTest(doctype), self.refused():
				call("frappe.client.insert", MANAGER, doc=self.new(doctype, "insert").as_dict())
		self.assertEqual({doctype: frappe.db.count(doctype) for doctype in LOCKED}, made)

	def test_nobody_changes_renames_or_deletes_them(self):
		for doctype in LOCKED:
			with product_change():
				name = self.new(doctype, "kept").insert().name
			for user in (MANAGER, "Administrator"):
				with self.subTest(doctype=doctype, user=user):
					frappe.set_user(user)
					with self.refused():
						frappe.get_doc(doctype, name).save()
					with self.refused():
						frappe.rename_doc(doctype, name, f"{name} new", force=True)
					with self.refused():
						frappe.delete_doc(doctype, name)
					frappe.set_user("Administrator")
			self.assertTrue(frappe.db.exists(doctype, name))

	def test_nobody_changes_the_rows_inside_them(self):
		"""Frappe can write one row of a record without saving the record."""
		with product_change():
			chart = self.new("Dashboard Chart", "row")
			chart.append("roles", {"role": "Stock User"})
			chart.insert()
			card = self.new("Number Card", "row").insert()
			board = self.new("Dashboard", "row")
			board.append("charts", {"chart": chart.name, "width": "Half"})
			board.append("cards", {"card": card.name})
			board.insert()
		for row, field, value in (
			(board.charts[0], "width", "Full"),
			(board.cards[0], "card", card.name),
			(chart.roles[0], "role", "Employee"),
		):
			copy = {
				key: row.get(key) for key in ("doctype", "parent", "parenttype", "parentfield", field)
			} | {"chart": row.get("chart"), "card": row.get("card")}
			for user in (MANAGER, "Administrator"):
				with self.subTest(row=row.doctype, user=user):
					with self.refused():
						call("frappe.client.save", user, doc={**row.as_dict(), field: value})
					with self.refused():
						call("frappe.client.insert", user, doc=copy)
					frappe.set_user(user)
					with self.refused():
						frappe.delete_doc(row.doctype, row.name)
					frappe.set_user("Administrator")

	def test_every_kind_of_row_inside_them_is_covered(self):
		"""Fails when a new version of Frappe adds a table to these records."""
		events = frappe.get_doc_hooks()
		for doctype in LOCKED:
			for table in frappe.get_meta(doctype).get_table_fields():
				with self.subTest(doctype=doctype, table=table.options):
					for event in ("before_insert", "validate", "on_trash"):
						self.assertIn(
							"sarathi_erp_adapter.dashboard_lock.refuse_row",
							events.get(table.options, {}).get(event, []),
						)

	def test_roles_of_other_records_are_not_locked(self):
		person(OFFICE, "Stock User", "Projects User")
		self.assertIn("Projects User", frappe.get_roles(OFFICE))

	def test_what_a_customer_already_made_keeps_working(self):
		with product_change():
			name = self.new("Dashboard Chart", "old").insert().name
		self.assertGreater(total(call(GET, OFFICE, chart_name=name)), 0)

	def test_updates_and_new_sites_may_change_them(self):
		for flag in BY_FRAPPE:
			with self.subTest(flag):
				before = frappe.flags.get(flag)
				frappe.flags[flag] = True
				try:
					self.new("Dashboard", flag).insert()
				finally:
					frappe.flags[flag] = before
		with self.assertRaises(ZeroDivisionError), product_change():
			1 / 0
		with self.refused():
			self.new("Dashboard", "after an error").insert()

	def test_a_data_import_may_not(self):
		frappe.flags.in_import = True
		try:
			with self.refused():
				self.new("Dashboard", "import").insert()
		finally:
			frappe.flags.in_import = False

	def test_a_request_cannot_set_the_flag(self):
		with self.refused():
			call(
				"frappe.desk.doctype.number_card.number_card.create_number_card",
				MANAGER,
				args=frappe.as_json(
					{**CARD, "label": f"P10 flag {self.tag}", "flags": {"sarathi_product_change": 1}}
				),
				flags={"sarathi_product_change": 1},
				sarathi_product_change=1,
			)
