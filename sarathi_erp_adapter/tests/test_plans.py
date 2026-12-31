# SPDX-License-Identifier: GPL-3.0-only
"""Plans, add-ons and the optional-app guard (story P1-11, architecture section 4.4).
Run: bench --site <site> run-tests --app sarathi_erp_adapter"""

import re
from pathlib import Path
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

APP = "sarathi_erp_adapter"
ROOT = Path(frappe.get_app_path(APP)).parent


def workspace_hidden(name):
	return frappe.db.get_value("Workspace", name, "is_hidden")


class TestPlanDefinitions(IntegrationTestCase):
	def test_the_hr_addon_covers_every_module_that_has_an_hrms_workspace(self):
		"""Issue 160: HRMS v16 keeps its workspaces in nine modules, not in "HR". A new HRMS module must be added to the add-on."""
		import json

		from sarathi_erp_adapter import plans

		root = Path(frappe.get_app_path("hrms"))
		modules = {json.loads(f.read_text())["module"] for f in root.glob("*/workspace/*/*.json")}
		self.assertGreaterEqual(len(modules), 9, "the HRMS workspaces were not found")
		self.assertEqual(
			modules - set(plans.ADDONS["hr_payroll"].modules),
			set(),
			"an HRMS workspace module is not hidden by the add-on",
		)

	def test_lite_and_manufacturing_are_defined_in_code_with_the_architecture_apps(self):
		from sarathi_erp_adapter import plans

		books = ("erpnext", "india_compliance", "whatsapp", "sarathi_erp_adapter")
		self.assertEqual(plans.PLANS["lite"].apps, books)
		self.assertEqual(plans.PLANS["manufacturing"].apps, books)
		self.assertEqual(set(plans.PLANS), {"lite", "manufacturing", "hr"})  # hr: test_hr_only.py
		self.assertIn("Manufacturing", plans.PLANS["lite"].hidden_modules)
		self.assertEqual(plans.PLANS["manufacturing"].hidden_modules, ())

	def test_hr_is_an_add_on_not_part_of_any_plan(self):
		from sarathi_erp_adapter import plans

		self.assertEqual(plans.ADDONS["hr_payroll"].app, "hrms")
		for plan in plans.PLANS.values():
			self.assertNotIn("hrms", plan.apps)

	def test_no_plan_and_no_base_add_on_needs_an_agpl_app(self):
		from sarathi_erp_adapter import plans

		agpl = {"crm", "helpdesk", "telephony", "raven"}
		for plan in plans.PLANS.values():
			self.assertFalse(agpl & set(plan.apps))
		for key, addon in plans.ADDONS.items():
			if key not in plans.SUITE_ADDONS:
				self.assertNotIn(addon.app, agpl)

	def test_the_agpl_add_ons_are_the_suite_add_ons_and_nothing_else_is(self):
		"""Story P5-14 (architecture section 4.4, decision P5-10): CRM, Helpdesk and Team Chat are add-ons that need a suite server."""
		from sarathi_erp_adapter import plans

		self.assertEqual(plans.SUITE_ADDONS, ("crm", "helpdesk", "raven", "telephony"))
		self.assertEqual(plans.ADDONS["crm"].app, "crm")
		self.assertEqual(plans.ADDONS["helpdesk"].app, "helpdesk")
		self.assertEqual(plans.ADDONS["raven"].app, "raven")
		self.assertEqual(plans.ADDONS["hr_payroll"].app, "hrms")
		self.assertEqual(plans.ADDONS["telephony"].app, "telephony")
		self.assertEqual(
			plans.SUITE_ONLY_APPS, ("crm", "helpdesk", "raven", "telephony", "sarathi_agpl_adapter")
		)

	def test_calling_can_be_chosen_without_customer_support(self):
		"""Story P9-04."""
		from sarathi_erp_adapter import plans

		self.assertEqual(plans.apps_for("lite", ["telephony"])[-2:], ["telephony", "sarathi_agpl_adapter"])
		self.assertNotIn("helpdesk", plans.apps_for("lite", ["telephony"]))
		self.assertTrue(plans.needs_suite(["telephony"]))
		# Customer Support needs Calling, so Calling is installed before it
		both = plans.apps_for("lite", ["helpdesk", "telephony"])
		self.assertLess(both.index("telephony"), both.index("helpdesk"))

	def test_calling_hides_nothing(self):
		"""A site that has Calling because of Customer Support may not have it in its add-ons: nothing of it may be hidden there."""
		from sarathi_erp_adapter import plans

		self.assertEqual(plans.ADDONS["telephony"].modules, ())

	def test_a_suite_add_on_also_installs_the_agpl_adapter_after_its_apps(self):
		from sarathi_erp_adapter import plans

		self.assertEqual(plans.apps_for("lite", ["crm"])[-2:], ["crm", "sarathi_agpl_adapter"])
		# whatever order the add-ons are given in, the apps come in the add-on table's order: hrms, crm, helpdesk, then the adapter
		both = plans.apps_for("manufacturing", ["helpdesk", "crm", "hr_payroll"])
		self.assertEqual(
			both, [*plans.PLANS["manufacturing"].apps, "hrms", "crm", "helpdesk", "sarathi_agpl_adapter"]
		)
		self.assertNotIn("sarathi_agpl_adapter", plans.apps_for("lite", ["hr_payroll"]))

	def test_needs_suite_says_which_tenants_need_a_suite_server(self):
		from sarathi_erp_adapter import plans

		self.assertFalse(plans.needs_suite([]))
		self.assertFalse(plans.needs_suite(["hr_payroll"]))
		self.assertTrue(plans.needs_suite(["hr_payroll", "crm"]))
		self.assertTrue(plans.needs_suite(["helpdesk"]))
		self.assertTrue(plans.needs_suite(["raven"]))

	def test_the_suite_add_ons_hide_the_modules_of_their_apps(self):
		"""FCRM, Lead Syncing and Domain Enrichment are CRM v16.10.0's modules (crm/modules.txt); Helpdesk has one, Helpdesk."""
		from sarathi_erp_adapter import plans

		self.assertEqual(plans.ADDONS["crm"].modules, ("FCRM", "Lead Syncing", "Domain Enrichment"))
		self.assertEqual(plans.ADDONS["helpdesk"].modules, ("Helpdesk",))

	def test_apps_for_adds_the_chosen_add_ons_after_the_plan_apps(self):
		from sarathi_erp_adapter import plans

		self.assertEqual(plans.apps_for("lite", ["hr_payroll"])[-1], "hrms")
		self.assertEqual(plans.apps_for("lite", []), list(plans.PLANS["lite"].apps))
		with self.assertRaises(ValueError):
			plans.apps_for("enterprise", [])
		with self.assertRaises(ValueError):
			plans.apps_for("lite", ["made_up"])

	def test_the_definitions_need_no_frappe_import(self):
		"""The platform repo reads this file to keep its own plan table identical."""
		text = (Path(frappe.get_app_path(APP)) / "plans.py").read_text()
		top = text.split("\ndef ", 1)[0]
		self.assertNotRegex(top, r"^(import|from) frappe", "frappe may only be imported inside functions")


class TestOptionalAppGuard(IntegrationTestCase):
	def test_an_installed_app_is_reported_installed(self):
		from sarathi_erp_adapter import plans

		self.assertTrue(plans.app_installed("erpnext"))

	def test_a_missing_app_is_reported_missing_and_nothing_is_imported(self):
		from sarathi_erp_adapter import plans

		with mock.patch("importlib.import_module") as imported:
			self.assertFalse(plans.app_installed("hrms_that_is_not_installed"))
			self.assertIsNone(plans.import_optional("hrms_that_is_not_installed", "hrms.hr.utils"))
			imported.assert_not_called()

	def test_an_installed_app_is_imported_on_request(self):
		from sarathi_erp_adapter import plans

		module = plans.import_optional("erpnext", "erpnext.hooks")
		self.assertEqual(module.__name__, "erpnext.hooks")


class TestPlanApplication(IntegrationTestCase):
	def setUp(self):
		self._conf = {k: frappe.conf.get(k) for k in ("sarathi_plan", "sarathi_addons")}
		self.addCleanup(self._restore)

	def _restore(self):
		for key, value in self._conf.items():
			if value is None:
				frappe.conf.pop(key, None)
			else:
				frappe.conf[key] = value

	def test_the_lite_plan_hides_the_manufacturing_workspaces(self):
		from sarathi_erp_adapter import plans

		frappe.conf["sarathi_plan"] = "lite"
		plans.apply()
		self.assertEqual(workspace_hidden("Manufacturing"), 1)
		self.assertEqual(workspace_hidden("Quality"), 1)

	def test_the_manufacturing_plan_shows_them_again(self):
		from sarathi_erp_adapter import plans

		frappe.conf["sarathi_plan"] = "lite"
		plans.apply()
		frappe.conf["sarathi_plan"] = "manufacturing"
		plans.apply()
		self.assertEqual(workspace_hidden("Manufacturing"), 0)
		self.assertEqual(workspace_hidden("Quality"), 0)

	def test_a_hidden_workspace_is_not_offered_to_a_normal_user_and_nothing_is_uninstalled(self):
		from frappe.desk.desktop import get_workspaces

		from sarathi_erp_adapter import plans

		frappe.conf["sarathi_plan"] = "lite"
		plans.apply()
		email = "sarathi-plan-test@example.com"
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "Plan",
				"send_welcome_email": 0,
				"roles": [{"role": "Accounts User"}],
			}
		).insert(ignore_permissions=True)
		self.assertNotIn("Workspace Manager", frappe.get_roles(email))
		frappe.set_user(email)
		self.addCleanup(frappe.set_user, "Administrator")
		offered = {page["name"] for page in get_workspaces()["pages"]}
		self.assertNotIn("Manufacturing", offered)
		self.assertNotIn("Quality", offered)
		self.assertIn("erpnext", frappe.get_installed_apps(), "hiding must never uninstall an app")
		self.assertTrue(frappe.db.exists("Workspace", "Manufacturing"))

	def test_an_unknown_or_unset_plan_changes_nothing(self):
		from sarathi_erp_adapter import plans

		frappe.conf["sarathi_plan"] = "manufacturing"
		plans.apply()
		for value in (None, "enterprise"):
			if value is None:
				frappe.conf.pop("sarathi_plan", None)
			else:
				frappe.conf["sarathi_plan"] = value
			plans.apply()
			self.assertEqual(workspace_hidden("Manufacturing"), 0)

	def test_applying_twice_changes_nothing(self):
		from sarathi_erp_adapter import plans

		frappe.conf["sarathi_plan"] = "lite"
		plans.apply()
		before = frappe.db.get_value("Workspace", "Manufacturing", "modified")
		plans.apply()
		self.assertEqual(frappe.db.get_value("Workspace", "Manufacturing", "modified"), before)

	def test_migrate_applies_the_plan(self):
		from sarathi_erp_adapter import install

		frappe.conf["sarathi_plan"] = "lite"
		install.after_migrate()
		self.assertEqual(workspace_hidden("Manufacturing"), 1)


class TestNoUninstall(IntegrationTestCase):
	def test_no_script_or_workflow_in_this_repo_uninstalls_or_removes_an_app(self):
		forbidden = re.compile("uninstall" + "-app|remove" + "-app|frappe.installer.remove" + "_app")
		for path in list(ROOT.rglob("*.py")) + list(ROOT.rglob("*.sh")) + list(ROOT.rglob("*.yml")):
			if ".git" in path.parts or "tests" in path.parts:
				continue
			self.assertIsNone(forbidden.search(path.read_text()), f"{path} must not uninstall an app")


class TestSuiteAddonVisibility(IntegrationTestCase):
	"""Story P5-14: removing an add-on hides it. Nothing here, or anywhere in the adapter, uninstalls an app (TestNoUninstall)."""

	def hidden_for(self, addons):
		from sarathi_erp_adapter import plans

		calls = {}

		def record(modules, hidden):
			calls[hidden] = set(modules)

		conf = {"sarathi_plan": "lite", "sarathi_addons": addons}
		with (
			mock.patch.object(plans, "_set_modules_hidden", side_effect=record),
			mock.patch.object(frappe, "conf", frappe._dict(conf)),
			mock.patch.object(frappe, "clear_cache"),
		):
			plans.apply()
		return calls

	def test_a_tenant_without_crm_or_helpdesk_has_their_modules_hidden(self):
		calls = self.hidden_for([])
		self.assertTrue({"FCRM", "Lead Syncing", "Domain Enrichment", "Helpdesk"} <= calls[1])

	def test_a_tenant_that_bought_crm_sees_crm_but_not_helpdesk(self):
		calls = self.hidden_for(["crm"])
		self.assertTrue({"FCRM", "Lead Syncing", "Domain Enrichment"} <= calls[0])
		self.assertIn("Helpdesk", calls[1])
		self.assertNotIn("FCRM", calls[1])

	def test_team_chat_is_hidden_until_it_is_bought(self):
		self.assertTrue({"Raven", "Raven Messaging", "Raven AI"} <= self.hidden_for(["crm"])[1])
		self.assertTrue({"Raven", "Raven Messaging", "Raven AI"} <= self.hidden_for(["raven"])[0])

	def test_removing_the_add_on_hides_it_again_and_uninstalls_nothing(self):
		with mock.patch("frappe.installer.remove_app", create=True) as remove:
			calls = self.hidden_for([])
		remove.assert_not_called()
		self.assertIn("FCRM", calls[1])
