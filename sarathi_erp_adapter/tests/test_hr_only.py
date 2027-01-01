# SPDX-License-Identifier: GPL-3.0-only
"""A client who bought Frappe HR only (P9-06): HR and payroll work, and what they did not buy is refused, not only hidden.

Needs a site with HRMS and is skipped elsewhere. The plan is set in the running process only; the site's own plan stays."""

import unittest

import frappe
from frappe.client import get as client_get
from frappe.client import get_count, get_list
from frappe.desk.form.load import getdoc
from frappe.desk.query_report import export_query
from frappe.desk.query_report import run as run_report
from frappe.desk.reportview import get as report_view
from frappe.desk.search import search_link
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import hr_only, plans
from sarathi_erp_adapter import modules_state as ms

HRMS = "hrms" in frappe.get_installed_apps()
NOT_BOUGHT = ("Sales Invoice", "Purchase Order", "Stock Entry", "Item", "Quotation", "Work Order")
EVERY_ROLE = (
	"System Manager",
	"HR Manager",
	"HR User",
	"Accounts Manager",
	"Accounts User",
	"Sales Manager",
	"Sales User",
	"Purchase Manager",
	"Purchase User",
	"Stock Manager",
	"Stock User",
	"Item Manager",
	"Manufacturing Manager",
	"Manufacturing User",
	"Workspace Manager",
)


def person(email: str, *roles: str) -> str:
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0}
		).insert(ignore_permissions=True)
	frappe.get_doc("User", email).add_roles(*roles)
	return email


class OnPlan(IntegrationTestCase):
	def setUp(self):
		kept = {k: frappe.conf.get(k) for k in ("sarathi_plan", "sarathi_addons")}

		def restore():
			frappe.set_user("Administrator")
			frappe.conf.update(kept)
			hr_only.forget()

		self.addCleanup(restore)

	def plan(self, name):
		frappe.conf["sarathi_plan"] = name
		hr_only.forget()


class TestOtherPlans(OnPlan):
	def test_nothing_is_blocked_on_any_other_plan(self):
		for name in ("lite", "manufacturing", None, "enterprise"):
			self.plan(name)
			self.assertEqual(hr_only.blocked_doctypes(), set(), name)
			self.assertFalse(hr_only.report_blocked("Sales Register"), name)
			self.assertTrue(ms.has_permission(frappe._dict(doctype="Sales Invoice")), name)
			self.assertEqual(ms.list_condition("x@example.com", doctype="Sales Invoice"), "", name)

	def test_a_change_of_plan_works_at_once_in_both_directions(self):
		self.plan("hr")
		self.assertIn("Sales Invoice", hr_only.blocked_doctypes())
		self.plan("lite")
		self.assertEqual(hr_only.blocked_doctypes(), set())

	def test_the_plan_does_not_depend_on_records_that_a_client_may_change(self):
		self.plan("hr")
		before = hr_only.blocked_doctypes()
		frappe.db.set_value("Module Def", "Selling", "app_name", "frappe")
		frappe.db.set_value("Module Def", "Accounts", {"app_name": None, "custom": 1})
		frappe.get_doc(
			{"doctype": "Custom Field", "dt": "ToDo", "fieldname": "x_all", "fieldtype": "Table"}
			| {"options": "Sales Invoice"}
		).db_insert()
		hr_only.forget()
		self.assertIn("Sales Invoice", before)
		self.assertEqual(before - hr_only.blocked_doctypes(), set())
		self.plan("hr")
		self.assertIn("Sales Invoice", hr_only.blocked_doctypes())


class TestWhatIsKept(OnPlan):
	def test_every_kept_type_exists(self):
		self.assertEqual({d for d in hr_only.KEEP if not frappe.db.exists("DocType", d)}, set())

	def test_only_erpnext_and_india_compliance_are_blocked(self):
		self.plan("hr")
		modules = {frappe.db.get_value("DocType", d, "module") for d in hr_only.blocked_doctypes()}
		apps = set(frappe.get_all("Module Def", {"name": ("in", modules)}, pluck="app_name"))
		self.assertEqual(apps, {"erpnext", "india_compliance"})

	def test_whatever_a_kept_or_hr_type_must_be_filled_with_is_kept(self):
		"""A bank account needs its bank and a vehicle its unit, or nobody could save one."""
		self.plan("hr")
		blocked = hr_only.blocked_doctypes()
		hr = frappe.get_all("Module Def", {"app_name": "hrms"}, pluck="name")
		ours = {*frappe.get_all("DocType", {"module": ("in", hr)}, pluck="name"), *hr_only.KEEP}
		needed = frappe.get_all(
			"DocField",
			{"parent": ("in", list(ours)), "fieldtype": "Link", "reqd": 1},
			["parent", "options"],
			as_list=True,
		)
		missing = {tuple(row) for row in needed if row[1] in blocked}
		# company assets are not part of the plan, so no settlement has any to list
		self.assertEqual(missing - {("Full and Final Asset", "Asset Movement")}, set())

	def test_the_rows_of_a_kept_type_are_kept_and_those_of_a_blocked_one_are_not(self):
		self.plan("hr")
		blocked = hr_only.blocked_doctypes()
		self.assertFalse({"Journal Entry Account", "Employee Education", "Holiday"} & blocked)
		self.assertTrue({"Sales Invoice Item", "Work Order Item", "Item Price", "Supplier"} <= blocked)


@unittest.skipUnless(HRMS, "needs a site with HRMS")
class TestRefused(OnPlan):
	"""The person has every role that ERPNext knows, as an owner could give to themselves."""

	def setUp(self):
		super().setUp()
		self.names = {}
		for doctype in NOT_BOUGHT:  # rows are enough: the question is who may see them
			doc = frappe.new_doc(doctype)
			doc.name = f"P9-06 {doctype}"
			doc.company = "_"
			if not frappe.db.exists(doctype, doc.name):
				doc.db_insert()
			self.names[doctype] = doc.name
		self.user = person("p906.everything@example.com", *EVERY_ROLE)

	def test_the_person_reaches_them_on_another_plan(self):
		"""Or the refusals below would prove nothing."""
		self.plan("manufacturing")
		frappe.set_user(self.user)
		for doctype, name in self.names.items():
			self.assertTrue(frappe.has_permission(doctype, "read", name), doctype)
			self.assertTrue(frappe.get_list(doctype, {"name": name}), doctype)

	def test_an_existing_record(self):
		self.plan("hr")
		frappe.set_user(self.user)
		for doctype, name in self.names.items():
			with self.subTest(doctype):
				for ptype in ("read", "write", "delete", "print", "email", "share", "export"):
					self.assertFalse(frappe.has_permission(doctype, ptype, name), ptype)
				with self.assertRaises(frappe.PermissionError):
					getdoc(doctype, name)
				with self.assertRaises(frappe.PermissionError):
					client_get(doctype, name)
				with self.assertRaises(frappe.PermissionError):
					frappe.get_print(doctype, name)

	def test_a_new_record(self):
		self.plan("hr")
		frappe.set_user(self.user)
		for doctype in NOT_BOUGHT:
			with self.subTest(doctype), self.assertRaises(frappe.PermissionError):
				frappe.client.insert({"doctype": doctype})

	def test_lists_counts_and_search_are_empty(self):
		self.plan("hr")
		frappe.set_user(self.user)
		for doctype, name in self.names.items():
			with self.subTest(doctype):
				self.assertEqual(get_list(doctype), [])
				self.assertFalse(get_count(doctype))
				self.assertEqual(search_link(doctype, "P9-06"), [])
				frappe.local.form_dict = frappe._dict(doctype=doctype, fields='["name"]')
				self.assertFalse(report_view())
				self.assertFalse(
					frappe.db.get_value(doctype, name, "name") is None, "the record itself is there"
				)

	def test_the_rest_api(self):
		from frappe.api import v1, v2

		self.plan("hr")
		frappe.set_user(self.user)

		for doctype, name in self.names.items():
			with self.subTest(doctype):
				frappe.local.form_dict = frappe._dict()
				self.assertEqual(v1.document_list(doctype), [])
				with self.assertRaises(frappe.PermissionError):
					v1.read_doc(doctype, name)
				with self.assertRaises(frappe.PermissionError):
					v2.read_doc(doctype, name)
				with self.assertRaises(frappe.PermissionError):
					v2.delete_doc(doctype, name)

	def test_reports(self):
		self.plan("hr")
		frappe.set_user(self.user)
		for name in (
			"Sales Register",
			"Purchase Register",
			"Stock Balance",
			"Gross Profit",
			"Balance Sheet",
			"GST Balance",
		):
			with self.subTest(name):
				with self.assertRaises(frappe.PermissionError):
					run_report(name, filters={})
				frappe.local.form_dict = frappe._dict(report_name=name, file_format_type="CSV", filters="{}")
				with self.assertRaises(frappe.PermissionError):
					export_query()

	def test_no_report_with_a_blocked_type_is_left_open(self):
		self.plan("hr")
		blocked = hr_only.blocked_doctypes()
		for name, ref in frappe.get_all("Report", fields=["name", "ref_doctype"], as_list=True):
			if ref in blocked:
				self.assertTrue(hr_only.report_blocked(name), name)

	def test_the_only_erpnext_reports_left_are_the_ones_hr_uses(self):
		self.plan("hr")
		shipped = frappe.get_all(
			"Report", {"module": ("in", hr_only.modules()), "is_standard": "Yes"}, pluck="name"
		)
		self.assertGreater(len(shipped), 100)
		self.assertEqual({r for r in shipped if not hr_only.report_blocked(r)}, hr_only.KEEP_REPORTS)

	def test_hr_reports_run(self):
		self.plan("hr")
		frappe.set_user(self.user)
		company = frappe.get_all("Company", pluck="name")[0]
		for name, filters in (
			("Salary Register", {"company": company, "from_date": "2026-12-01", "to_date": "2026-12-31"}),
			(
				"Employee Leave Balance",
				{"company": company, "from_date": "2026-12-01", "to_date": "2026-12-31"},
			),
		):
			self.assertIn("result", run_report(name, filters=filters))

	def test_the_menus_offer_only_what_the_client_has(self):
		from frappe.boot import get_bootinfo

		self.plan("hr")
		frappe.set_user(self.user)
		frappe.clear_cache(user=self.user)
		boot = get_bootinfo()
		blocked = hr_only.blocked_doctypes()
		for field in ("can_read", "can_create", "can_search", "can_get_report"):
			self.assertFalse(set(boot.user[field]) & blocked, field)
		self.assertIn("Employee", boot.user.can_read)
		self.assertFalse([r for r in boot.allowed_reports if hr_only.report_blocked(r)])
		self.assertIn("Salary Register", boot.allowed_reports)
		apps = {a["app_name"]: a for a in boot.app_data}
		self.assertFalse(apps["erpnext"]["on_apps_screen"])
		self.assertFalse(apps["erpnext"]["dock"])
		self.assertTrue(apps["hrms"]["on_apps_screen"])
		self.assertFalse(
			[s for s in boot.module_sidebars.values() if s.get("app") in ("erpnext", "india_compliance")]
		)
		self.assertTrue([s for s in boot.module_sidebars.values() if s.get("app") == "hrms"])
		pages = {p["name"] for p in boot.workspaces["pages"]}
		self.assertFalse(pages & {"Selling", "Buying", "Stock", "Manufacturing"})
		self.assertIn("sales-invoice", boot.sarathi_not_in_plan)
		self.assertNotIn("employee", boot.sarathi_not_in_plan)
		self.assertIn(boot.home_shell, boot.module_sidebars)
		for names in boot.canonical_shell.values():
			self.assertLessEqual(set(names.values()), set(boot.module_sidebars))


@unittest.skipUnless(HRMS, "needs a site with HRMS")
class TestHrCannotGo(OnPlan):
	def test_hr_cannot_be_switched_off_for_a_client_who_has_nothing_else(self):
		self.plan("hr")
		with self.assertRaisesRegex(ValueError, "Frappe HR"):
			ms.take_off("hr_payroll")
		self.assertIn("hrms", frappe.get_installed_apps())


class TestThePlan(unittest.TestCase):
	def test_hr_comes_with_the_plan_and_once(self):
		self.assertEqual(plans.PLANS["hr"].label, "Frappe HR")
		self.assertEqual(plans.apps_for("hr").count("hrms"), 1)
		self.assertEqual(plans.apps_for("hr"), plans.apps_for("hr", ["hr_payroll"]))
		self.assertIn("crm", plans.apps_for("hr", ["crm"]))
