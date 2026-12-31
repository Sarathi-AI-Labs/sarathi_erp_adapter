# SPDX-License-Identifier: GPL-3.0-only
"""My Modules (story P8-06): who may ask for a change, which changes are taken, and what the server's helper is given."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from sarathi_erp_adapter import modules_state as ms
from sarathi_erp_adapter import my_modules as mm

OWNER, OTHER = "p806.owner@example.com", "p806.other@example.com"
STATES = {
	"hr_payroll": ms.ON,
	"whatsapp": ms.REMOVED,
	"crm": ms.NEVER,
	"helpdesk": ms.ON,
	"telephony": ms.ON,
	"raven": ms.NEVER,
}


def user(email: str, *roles: str) -> None:
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "P806", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
	frappe.get_doc("User", email).add_roles(*roles)


class TestMyModules(IntegrationTestCase):
	def setUp(self):
		user(OWNER, mm.ROLE)
		user(OTHER, "System Manager")
		frappe.db.delete(mm.DOCTYPE)
		self.states = dict(STATES)
		for p in (
			patch.object(ms, "states", side_effect=lambda: dict(self.states)),
			patch.dict(
				frappe.conf, {"sarathi_plan": "manufacturing"}
			),  # on Frappe HR, HR cannot be asked off
		):
			p.start()
			self.addCleanup(p.stop)
		frappe.set_user(OWNER)
		self.addCleanup(frappe.set_user, "Administrator")

	def later(self, **kw) -> str:
		return str(add_to_date(now_datetime(), **(kw or {"hours": 2})))

	def test_only_the_account_owner_may_look_or_ask(self):
		frappe.set_user(OTHER)
		for call in (
			mm.overview,
			lambda: mm.request_change("hr_payroll", "Remove"),
			lambda: mm.cancel("x"),
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_the_screen_shows_every_module_and_the_open_request(self):
		name = mm.request_change("hr_payroll", "Remove", self.later())["name"]
		out = mm.overview()
		self.assertEqual([m["key"] for m in out["modules"]], list(ms.MODULES))
		self.assertEqual({m["key"]: m["action"] for m in out["modules"]}["whatsapp"], "Add")
		self.assertEqual(out["open"]["name"], name)

	def test_a_time_in_the_past_and_a_wrong_module_or_action_are_refused(self):
		for bad in (
			("hr_payroll", "Remove", self.later(hours=-1)),
			("raven", "Remove", None),
			("hr_payroll", "Drop", None),
		):
			with self.assertRaises(frappe.ValidationError):
				mm.request_change(*bad)
		self.assertEqual(frappe.db.count(mm.DOCTYPE), 0)

	def test_a_change_that_changes_nothing_is_refused(self):
		for key, action in (("hr_payroll", "Add"), ("whatsapp", "Remove"), ("crm", "Remove")):
			with self.assertRaises(frappe.ValidationError):
				mm.request_change(key, action)

	def test_calling_cannot_be_asked_off_while_customer_support_is_on(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Customer Support"):
			mm.request_change("telephony", "Remove")

	def test_what_the_plan_is_made_of_cannot_be_asked_off(self):
		with patch.dict(frappe.conf, {"sarathi_plan": "hr"}):
			with self.assertRaisesRegex(frappe.ValidationError, "Frappe HR"):
				mm.request_change("hr_payroll", "Remove")
		self.assertEqual(frappe.db.count(mm.DOCTYPE), 0)

	def test_one_change_at_a_time(self):
		mm.request_change("hr_payroll", "Remove", self.later())
		with self.assertRaises(frappe.ValidationError):
			mm.request_change("whatsapp", "Add")

	def test_a_module_never_added_goes_to_sarathi_and_never_to_the_helper(self):
		out = mm.request_change("crm", "Add")
		self.assertEqual(out["status"], mm.ASKED)
		self.assertIsNone(mm.due())
		self.states["crm"] = ms.ON  # Sarathi added it
		mm.due()
		self.assertEqual(frappe.db.get_value(mm.DOCTYPE, out["name"], "status"), "Done")

	def test_the_helper_gets_a_request_only_when_its_time_has_come(self):
		name = mm.request_change("hr_payroll", "Remove", self.later())["name"]
		self.assertIsNone(mm.due())
		frappe.db.set_value(mm.DOCTYPE, name, "run_at", self.later(minutes=-1))
		self.assertEqual(
			mm.due(), {"name": name, "action": "Remove", "module": "hr_payroll", "status": "Waiting"}
		)

	def test_the_result_reaches_the_person_who_asked(self):
		name = mm.request_change("hr_payroll", "Remove")["name"]
		mm.started(name)
		self.assertEqual(mm.due()["status"], "Running")  # a helper that was interrupted finds it again
		mm.finished(name, ok=False, message="the disk is full", seconds=31)
		row = frappe.get_doc(mm.DOCTYPE, name)
		self.assertEqual((row.status, row.seconds), ("Failed", 31))
		self.assertIsNone(mm.due())
		self.assertTrue(frappe.db.exists("Notification Log", {"for_user": OWNER, "document_name": name}))

	def test_a_waiting_request_can_be_cancelled_and_a_running_one_not(self):
		name = mm.request_change("hr_payroll", "Remove", self.later())["name"]
		mm.cancel(name)
		self.assertEqual(frappe.db.get_value(mm.DOCTYPE, name, "status"), "Cancelled")
		name = mm.request_change("hr_payroll", "Remove")["name"]
		mm.started(name)
		with self.assertRaises(frappe.ValidationError):
			mm.cancel(name)

	def test_nobody_writes_a_request_past_these_checks(self):
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc(
				{"doctype": mm.DOCTYPE, "module": "crm", "action": "Add", "status": "Waiting"}
			).insert()

	def test_the_address_of_a_removed_module_says_it_is_switched_off(self):
		with patch.object(ms, "removed", return_value={"crm": {}}):
			self.assertTrue(mm.SwitchedOffPage("crm/leads").can_render())
			self.assertFalse(mm.SwitchedOffPage("crmx").can_render())
			self.assertFalse(mm.SwitchedOffPage("helpdesk").can_render())
		self.assertFalse(mm.SwitchedOffPage("crm").can_render())
