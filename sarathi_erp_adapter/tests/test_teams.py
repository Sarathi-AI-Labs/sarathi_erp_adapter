# SPDX-License-Identifier: GPL-3.0-only
"""What each team may read and do (P10-03). Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_teams"""

import frappe
from frappe.permissions import get_all_perms
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import teams
from sarathi_erp_adapter.tests.test_dashboard_access import person

CHANGES = ("create", "write", "submit", "cancel", "delete", "amend", "import", "share")
RULE = ("role", "permlevel", "if_owner", "read", "select", "report", "export", "print", "email", *CHANGES)


def rules(table: str, doctype: str) -> list[tuple]:
	rows = frappe.get_all(table, filters={"parent": doctype}, fields=list(RULE), limit=0)
	return sorted(tuple(str(row[key] or 0) for key in RULE) for row in rows)


def everybody_reads(doctype: str) -> bool:
	"""Item, for one: ERPNext lets every person of the desk read it."""
	open_to = {p.role for p in frappe.get_meta(doctype).permissions if p.read and not p.permlevel}
	return bool(open_to & {"All", "Desk User"})


class TestTeams(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")

	def tearDown(self):
		frappe.set_user("Administrator")

	def viewer(self, key: str) -> str:
		return person(f"p10.view.{key}@example.com", *teams.roles_for(key, teams.VIEW))

	def test_a_viewer_reads_the_teams_records_and_changes_none(self):
		for key in teams.available():
			user = self.viewer(key)
			for doctype in teams.reads_of(key):
				with self.subTest(team=key, doctype=doctype):
					self.assertTrue(frappe.has_permission(doctype, "read", user=user))
					frappe.set_user(user)
					frappe.get_list(doctype, limit=1)
					frappe.set_user("Administrator")
					for change in CHANGES:
						self.assertFalse(frappe.has_permission(doctype, change, user=user), change)

	def test_a_viewer_is_refused_what_only_other_teams_read(self):
		everything = {d for key in teams.available() for d in teams.reads_of(key)}
		for key in teams.available():
			user = self.viewer(key)
			for doctype in everything - set(teams.reads_of(key)):
				if everybody_reads(doctype):
					continue
				with self.subTest(team=key, doctype=doctype):
					frappe.set_user(user)
					self.assertRaises(frappe.PermissionError, frappe.get_list, doctype, limit=1)
					frappe.set_user("Administrator")

	def test_marketing_works_with_leads_but_never_sees_stock_or_production(self):
		user = person("p10.work.marketing@example.com", *teams.roles_for("marketing", teams.WORK))
		frappe.set_user(user)
		lead = frappe.get_doc({"doctype": "Lead", "lead_name": "P10 lead"}).insert()
		lead.job_title = "Buyer"
		lead.save()
		self.assertRaises(frappe.PermissionError, lead.delete)
		for doctype in ("Bin", "Stock Ledger Entry", "Stock Entry", "Work Order", "Production Plan"):
			with self.subTest(doctype=doctype):
				self.assertRaises(frappe.PermissionError, frappe.get_list, doctype, limit=1)

	def test_salaries_need_the_payroll_role(self):
		if not frappe.db.exists("DocType", "Salary Slip"):
			self.skipTest("Frappe HR is not installed")
		owner = self.viewer("owner")
		self.assertFalse(frappe.has_permission("Salary Slip", "read", user=owner))
		self.assertFalse(frappe.has_permission("Salary Slip", "read", user=self.viewer("hr")))
		frappe.get_doc("User", owner).add_roles(teams.PAYROLL)
		self.assertTrue(frappe.has_permission("Salary Slip", "read", user=owner))
		self.assertFalse(frappe.has_permission("Salary Slip", "write", user=owner))

	def test_the_owner_reads_every_team(self):
		for key in teams.available():
			self.assertLessEqual(set(teams.reads_of(key)), set(teams.reads_of("owner")), key)

	def test_our_copies_of_the_standard_rules_are_still_the_standard_ones(self):
		"""Adding a role to a record type copies its rules, and Frappe then stops looking at the standard ones."""
		# rules that others add on top: Frappe HR's self service, and the commands of ours that Core may run
		added = {*teams.role_names(), "Employee Self Service", "Sarathi Automation"}
		for doctype in teams.changed_doctypes():
			copy, standard = rules("Custom DocPerm", doctype), rules("DocPerm", doctype)
			with self.subTest(doctype=doctype):
				self.assertEqual([row for row in standard if row not in copy], [], "missing or changed")
				extra = {row[0] for row in copy if row not in standard and not self.from_hr(doctype, row)}
				self.assertLessEqual(extra, added, "no longer in the standard rules")

	def test_a_new_version_changes_the_copies_but_not_what_the_customer_changed(self):
		"""ERPNext changes, adds and removes a rule; the copies follow, except where the customer has set something else."""

		def as_new():
			frappe.db.delete("Custom DocPerm", {"parent": "Lead"})
			teams._remember({k: v for k, v in teams._remembered().items() if k != "Lead"})
			teams.apply()

		as_new()
		self.addCleanup(as_new)
		now = teams._standard("Lead")
		older = {key: list(values) for key, values in now.items()}
		user, manager = "Sales User|0|0", "Sales Manager|0|0"
		export = teams.ALLOWED.index("export")
		older[user][export] = 1 - now[user][export]
		older[manager][export] = 1 - now[manager][export]
		older["Projects User|0|0"] = [1] * len(teams.ALLOWED)
		added = next(k for k in now if k not in (user, manager))
		del older[added]

		def copy(key, delete=False):
			role, level, own = key.split("|")
			at = {"parent": "Lead", "role": role, "permlevel": level, "if_owner": own}
			if delete:
				frappe.db.delete("Custom DocPerm", at)
			return frappe.db.get_value("Custom DocPerm", at, ["name", *teams.ALLOWED], as_dict=True)

		# the site as the older version left it; the customer took "print" from the managers
		frappe.db.set_value("Custom DocPerm", copy(user).name, "export", older[user][export])
		frappe.db.set_value(
			"Custom DocPerm", copy(manager).name, {"export": older[manager][export], "print": 0}
		)
		copy(added, delete=True)
		teams._insert("Lead", "Projects User|0|0", older["Projects User|0|0"])
		teams._remember({**teams._remembered(), "Lead": older})

		teams.apply()
		self.assertEqual(copy(user).export, now[user][export])
		self.assertTrue(copy(added))
		self.assertFalse(copy("Projects User|0|0"))
		self.assertEqual((copy(manager).export, copy(manager).print), (older[manager][export], 0))
		self.assertEqual(teams._remembered()["Lead"], now)

	def from_hr(self, doctype: str, row: tuple) -> bool:
		"""Frappe HR opens the private fields of an employee (level 1) with rules of its own."""
		return doctype == "Employee" and row[1] == "1" and row[0] in ("Employee", "HR User", "HR Manager")

	def test_setup_twice_changes_nothing_and_keeps_the_customers_rules(self):
		row = frappe.db.get_value("Custom DocPerm", {"parent": "Lead", "role": "Sales User"}, "name")
		frappe.db.set_value("Custom DocPerm", row, "export", 0)
		fields = ["name", "modified", "parent", "role"]
		before = frappe.get_all("Custom DocPerm", fields=fields, order_by="name", limit=0)
		teams.apply()
		self.assertEqual(frappe.get_all("Custom DocPerm", fields=fields, order_by="name", limit=0), before)
		self.assertEqual(frappe.db.get_value("Custom DocPerm", row, "export"), 0)

	def test_a_changed_rule_of_ours_is_put_back(self):
		row = frappe.db.get_value("Custom DocPerm", {"parent": "Bin", "role": "Sarathi Stock View"}, "name")
		frappe.db.set_value("Custom DocPerm", row, "write", 1)
		teams.apply()
		self.assertEqual(frappe.db.get_value("Custom DocPerm", row, "write"), 0)

	def test_our_roles_can_do_nothing_else(self):
		"""A role of ours in a record type that no team lists would be a mistake nobody sees."""
		listed = set(teams.changed_doctypes())
		for role in teams.role_names():
			self.assertLessEqual({p.parent for p in get_all_perms(role)}, listed, role)
