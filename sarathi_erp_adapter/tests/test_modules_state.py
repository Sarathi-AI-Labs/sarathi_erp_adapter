# SPDX-License-Identifier: GPL-3.0-only
"""Modules on and off (P8-05). The second class needs a site with HRMS and is skipped elsewhere."""

import unittest
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import modules_state as ms
from sarathi_erp_adapter.tests.on_plan import needs_books

BASE = ["frappe", "erpnext", "india_compliance", "whatsapp", "sarathi_erp_adapter"]
AGPL = "sarathi_agpl_adapter"


class TestWhichApps(unittest.TestCase):
	def test_states_follow_the_installed_list_and_the_record_of_removed_modules(self):
		states = ms.states_of([*BASE, "hrms"], {"crm": {}})
		self.assertEqual(
			states,
			{
				"hr_payroll": "On",
				"whatsapp": "On",
				"crm": "Removed",
				"helpdesk": "Never added",
				"telephony": "Never added",
				"raven": "Never added",
			},
		)

	def test_the_agpl_adapter_leaves_with_the_last_full_build_module(self):
		both = [*BASE, "crm", "telephony", "helpdesk", AGPL]
		self.assertEqual(ms.apps_to_take_off("crm", both), ["crm"])
		self.assertEqual(ms.apps_to_take_off("crm", [*BASE, "crm", AGPL]), [AGPL, "crm"])
		self.assertEqual(ms.apps_to_take_off("hr_payroll", [*both, "hrms"]), ["hrms"])

	def test_team_chat_goes_alone_and_keeps_the_adapter_for_the_others(self):
		self.assertEqual(ms.apps_to_take_off("raven", [*BASE, "crm", "raven", AGPL]), ["raven"])
		self.assertEqual(ms.apps_to_take_off("raven", [*BASE, "raven", AGPL]), [AGPL, "raven"])

	def test_helpdesk_keeps_calling_on(self):
		"""Calling is a module of its own: removing Helpdesk does not remove it."""
		self.assertEqual(
			ms.apps_to_take_off("helpdesk", [*BASE, "telephony", "helpdesk", AGPL]), ["helpdesk"]
		)

	def test_calling_cannot_go_while_helpdesk_is_on(self):
		with self.assertRaisesRegex(ValueError, "Customer Support"):
			ms.apps_to_take_off("telephony", [*BASE, "telephony", "helpdesk", AGPL])
		self.assertEqual(ms.apps_to_take_off("telephony", [*BASE, "telephony", AGPL]), [AGPL, "telephony"])

	def test_an_unknown_module_is_refused(self):
		with self.assertRaisesRegex(ValueError, "unknown module"):
			ms.apps_to_take_off("made_up", BASE)

	def test_apps_return_to_their_old_place_in_the_hook_order(self):
		full = ["frappe", "erpnext", "hrms", "india_compliance", "whatsapp", "sarathi_erp_adapter"]
		off = [a for a in full if a != "hrms"]
		self.assertEqual(ms.with_apps(off, {"hrms": ["frappe", "erpnext"]}), full)

	def test_two_removed_modules_return_in_any_order(self):
		full = [*BASE, "crm", "telephony", AGPL]
		places = ms.places(full, ["crm", "telephony", AGPL])
		self.assertEqual(ms.with_apps(BASE, places), full)
		one = ms.with_apps(BASE, {"telephony": places["telephony"]})
		self.assertEqual(ms.with_apps(one, {"crm": places["crm"], AGPL: places[AGPL]}), full)

	def test_only_waiting_jobs_of_the_module_on_this_site_are_dropped(self):
		def job(site, method):
			return mock.Mock(kwargs={"site": site, "method": method})

		hr, erp = job("a", "hrms.hr.utils.allocate"), job("a", "erpnext.stock.reorder_item.reorder_item")
		other = job("b", "hrms.hr.utils.allocate")
		function = job("a", mock.Mock(__module__="hrms.payroll.utils"))
		queue = mock.Mock(jobs=[hr, erp, other, function])
		self.assertEqual(ms.drop_waiting_jobs(["hrms"], [queue], "a"), 2)
		hr.delete.assert_called_once()
		function.delete.assert_called_once()
		erp.delete.assert_not_called()
		other.delete.assert_not_called()

	def test_a_site_with_nothing_removed_pays_nothing(self):
		with (
			mock.patch.object(ms, "removed", return_value={}),
			mock.patch.object(ms, "removed_doctypes") as slow,
		):
			self.assertTrue(ms.has_permission(frappe._dict(doctype="Salary Slip"), "read", "x@example.com"))
			self.assertEqual(ms.list_condition("x@example.com", doctype="Salary Slip"), "")
			slow.assert_not_called()


class TestWhoseModules(IntegrationTestCase):
	def test_an_apps_modules_are_those_it_ships_whatever_a_client_writes(self):
		frappe.db.set_value("Module Def", "Selling", "app_name", "frappe")
		frappe.db.set_value("Module Def", "Website", "app_name", "erpnext")
		self.assertIn("Selling", ms._modules_of(["erpnext"]))
		self.assertNotIn("Website", ms._modules_of(["erpnext"]))
		self.assertEqual(ms._modules_of([]), [])

	def test_an_app_that_is_not_on_this_server_has_none(self):
		self.assertEqual(ms._modules_of(["not_on_this_server"]), [])


@unittest.skipUnless("hrms" in frappe.get_installed_apps(), "needs a site with HRMS")
@needs_books
class TestHrOffAndOn(IntegrationTestCase):
	JOB = "hrms.hr.utils.allocate_earned_leaves"

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(self._on)
		if not frappe.db.exists("User", "hr.person@example.com"):
			user = frappe.get_doc(
				{
					"doctype": "User",
					"email": "hr.person@example.com",
					"first_name": "HR",
					"send_welcome_email": 0,
				}
			).insert()
			user.add_roles("HR User", "HR Manager", "Accounts User", "Sales User")
		if not frappe.db.exists("Leave Type", "Module Test"):
			frappe.get_doc({"doctype": "Leave Type", "leave_type_name": "Module Test"}).insert()
		frappe.db.commit()

	def _on(self):
		frappe.set_user("Administrator")
		if ms.states()["hr_payroll"] == "Removed":
			ms.put_back("hr_payroll")

	def test_removed_and_added_back(self):
		order = list(frappe.get_installed_apps())
		frappe.db.set_value("Scheduled Job Type", {"method": self.JOB}, "stopped", 1)
		reports = frappe.get_all("Report", {"module": "Payroll", "disabled": 0}, pluck="name")
		self.assertTrue(reports)
		frappe.db.set_value("Report", reports[0], "disabled", 1)  # the customer's own choice
		self.addCleanup(
			frappe.db.commit
		)  # runs second: the test commits, so each run left one more report switched off
		self.addCleanup(frappe.db.set_value, "Report", reports[0], "disabled", 0)
		switched_off = frappe.get_all("Report", {"module": "Payroll", "disabled": 1}, pluck="name")
		shown = frappe.get_all("Workspace", {"module": "Payroll", "is_hidden": 0}, pluck="name")
		self.assertTrue(shown)

		ms.take_off("hr_payroll")

		self.assertEqual(ms.states()["hr_payroll"], "Removed")
		self.assertNotIn("hrms", frappe.get_installed_apps())
		self.assertFalse(frappe.get_all("Scheduled Job Type", {"method": ("like", "hrms.%")}))
		self.assertFalse(
			[m for m in frappe.get_hooks("doc_events").get("Employee", {}).values() if "hrms" in str(m)]
		)
		self.assertFalse(frappe.get_all("Workspace", {"module": "Payroll", "is_hidden": 0}))
		self.assertFalse(frappe.get_all("Report", {"module": "Payroll", "disabled": 0}))
		self.assertTrue(frappe.db.exists("Leave Type", "Module Test"), "the record itself is kept")

		self.assertGreater(ms.overview()["hr_payroll"]["records"], 0)
		ms.check("hr_payroll", "Removed")
		with self.assertRaises(frappe.ValidationError):
			ms.check("hr_payroll", "On")

		frappe.set_user("hr.person@example.com")
		self.assertEqual(frappe.get_list("Leave Type"), [])
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc("Leave Type", "Module Test").check_permission("read")
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc({"doctype": "Leave Type", "leave_type_name": "New"}).insert()
		self.assertTrue(frappe.has_permission("Customer", "read"), "ERPNext is untouched")
		frappe.get_list("Employee")
		boot = frappe._dict(user=frappe._dict(can_read=["Leave Type", "Customer"], name="x"))
		ms.hide_from_boot(boot)
		self.assertEqual(boot["sarathi_switched_off"]["leave-type"], "HR & Payroll")
		self.assertEqual(boot.user.can_read, ["Customer"])

		frappe.set_user("Administrator")
		self.assertIn("already removed", ms.take_off("hr_payroll")["message"])

		ms.put_back("hr_payroll")
		self.assertEqual(frappe.get_installed_apps(), order)
		self.assertEqual(frappe.db.get_value("Scheduled Job Type", {"method": self.JOB}, "stopped"), 1)
		self.assertCountEqual(
			frappe.get_all("Report", {"module": "Payroll", "disabled": 1}, pluck="name"), switched_off
		)
		self.assertCountEqual(
			frappe.get_all("Workspace", {"module": "Payroll", "is_hidden": 0}, pluck="name"), shown
		)
		self.assertIn("already on", ms.put_back("hr_payroll")["message"])
		frappe.set_user("hr.person@example.com")
		self.assertTrue(frappe.get_list("Leave Type", {"name": "Module Test"}))

	def test_around_a_migrate_the_module_is_on_the_list_and_then_off_again(self):
		ms.take_off("hr_payroll")
		ms.before_safe_migrate()
		self.assertIn("hrms", frappe.get_installed_apps())
		self.assertEqual(
			ms.states()["hr_payroll"], "Removed", "a migrate that fails half-way must not lose the state"
		)
		ms.before_safe_migrate()  # a second try after a failure
		ms.after_safe_migrate()
		self.assertNotIn("hrms", frappe.get_installed_apps())
		self.assertFalse(frappe.get_all("Scheduled Job Type", {"method": ("like", "hrms.%")}))

	def test_a_failure_half_way_leaves_the_module_on(self):
		order = list(frappe.get_installed_apps())
		with mock.patch.object(ms, "_sync_jobs", side_effect=[frappe.QueueOverloaded, None]):
			with self.assertRaises(frappe.QueueOverloaded):
				ms.take_off("hr_payroll")
		self.assertEqual(frappe.get_installed_apps(), order)
		self.assertEqual(ms.states()["hr_payroll"], "On")
