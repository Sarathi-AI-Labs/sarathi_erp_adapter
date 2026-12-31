# SPDX-License-Identifier: GPL-3.0-only
"""Stories P4-11, P4-12, P4-13 on a bench. Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_command_modes"""

import uuid
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import (
	command_modes,
	command_policy,
	command_rules,
	core_auth,
	core_tokens,
	service_user,
)
from sarathi_erp_adapter.tests.on_plan import needs_books
from sarathi_erp_adapter.tests.test_core_auth import make_user, pair, purge_fixtures


def cmd(mode, ref=None, ctype="workorder.propose", **payload):
	c = {
		"command_id": str(uuid.uuid4()),
		"command_type": ctype,
		"command_version": 1,
		"tenant": frappe.local.site,
		"mode": mode,
		"issued_at": "2026-12-19T09:00:00Z",
		"payload": {"item_code": "P414-ITEM", "quantity": "5", **payload},
	}
	if ref:
		c["user_request_ref"] = ref
	return c


def settings(values):
	"""Pretend the site files hold `values` (what `command_modes.site_setting` reads)."""
	return mock.patch.object(
		command_modes, "site_setting", side_effect=lambda key, default=None: values.get(key, default)
	)


class TestCommandModes(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(purge_fixtures, frappe.utils.now_datetime())

	def setUp(self):
		self.priv, self.pub = pair()
		core_auth.set_keys("adapter-t-1", self.priv, "core-t-1", pair()[1], "http://core.invalid")
		service_user.apply()
		self.addCleanup(frappe.set_user, "Administrator")
		for code in ("P414-ITEM", "P414-RAW"):
			if not frappe.db.exists("Item", code):
				frappe.get_doc(
					{
						"doctype": "Item",
						"item_code": code,
						"item_group": "All Item Groups",
						"stock_uom": "Nos",
						"is_stock_item": 1,
						"gst_hsn_code": "85044090",
					}
				).insert(ignore_permissions=True)
		self.make_bom()

	def make_bom(self, item="P414-ITEM"):
		if frappe.db.exists("BOM", {"item": item, "is_default": 1, "docstatus": 1}):
			return
		company = frappe.db.get_single_value("Global Defaults", "default_company")
		bom = frappe.get_doc(
			{
				"doctype": "BOM",
				"item": item,
				"quantity": 1,
				"company": company,
				"is_default": 1,
				"is_active": 1,
				"items": [{"item_code": "P414-RAW", "qty": 1, "rate": 10, "uom": "Nos"}],
			}
		)
		bom.insert(ignore_permissions=True)
		bom.submit()

	def ref(self, user):
		return core_tokens.sign(self.priv, "adapter-t-1", frappe.local.site, user, [])

	def test_the_service_user_has_only_the_automation_role_and_it_is_idempotent(self):
		name = command_policy.service_user(frappe.local.site)
		service_user.apply()
		roles = {r.role for r in frappe.get_doc("User", name).roles}
		self.assertEqual(roles, {"Sarathi Automation"})
		self.assertEqual(frappe.db.get_value("Role", "Sarathi Automation", "desk_access"), 0)

	def test_automation_can_create_work_orders_but_not_submit_or_touch_invoices(self):
		name = command_policy.service_user(frappe.local.site)
		self.assertTrue(frappe.has_permission("Work Order", "create", user=name))
		self.assertFalse(frappe.has_permission("Work Order", "submit", user=name))
		self.assertFalse(frappe.has_permission("Sales Invoice", "read", user=name))

	def test_the_allowlist_and_approver_are_read_from_the_site_files_now_not_from_the_60_second_cache(self):
		from frappe.installer import update_site_config

		self.addCleanup(update_site_config, "sarathi_p601_probe", None)
		frappe.local.conf["sarathi_p601_probe"] = (
			"stale"  # what a long-lived web process holds after the file changed
		)
		update_site_config("sarathi_p601_probe", "fresh")
		self.assertEqual(command_modes.site_setting("sarathi_p601_probe"), "fresh")
		self.assertIsNone(command_modes.site_setting("sarathi_p601_nothing"))
		frappe.local.conf.pop("sarathi_p601_probe", None)

	def test_an_autonomous_command_off_the_allowlist_is_refused(self):
		claims = {"user": command_policy.service_user(frappe.local.site), "capabilities": ["commands:run"]}
		with settings({"sarathi_autonomous_commands": []}), self.assertRaises(command_rules.Rejected) as e:
			command_modes.run_as(cmd("autonomous"), claims)
		self.assertEqual(e.exception.code, "not_allowed")

	def test_an_autonomous_command_must_come_from_the_service_user_not_a_person(self):
		with (
			settings({"sarathi_autonomous_commands": ["workorder.propose"]}),
			self.assertRaises(command_rules.Rejected) as e,
		):
			command_modes.run_as(
				cmd("autonomous"), {"user": "Administrator", "capabilities": ["commands:run"]}
			)
		self.assertEqual(e.exception.code, "bad_actor")

	def test_an_allowlisted_autonomous_command_runs_as_the_service_user(self):
		name = command_policy.service_user(frappe.local.site)
		with settings({"sarathi_autonomous_commands": ["workorder.propose"]}):
			self.assertEqual(
				command_modes.run_as(cmd("autonomous"), {"user": name, "capabilities": []}), name
			)
		self.assertEqual(frappe.session.user, name)

	def test_a_user_command_runs_as_the_user_in_the_signed_reference_not_a_name_core_supplies(self):
		asha = make_user("p411.asha@example.com", ["Manufacturing User"])
		other = make_user("p411.other@example.com", ["Manufacturing User"])
		self.assertEqual(
			command_modes.run_as(cmd("user_initiated", self.ref(asha)), {"user": asha, "capabilities": []}),
			asha,
		)
		frappe.set_user("Administrator")
		# Core's token says `other`, the reference says asha: refused, and the session is untouched
		with self.assertRaises(command_rules.Rejected) as e:
			command_modes.run_as(cmd("user_initiated", self.ref(asha)), {"user": other, "capabilities": []})
		self.assertEqual((e.exception.code, frappe.session.user), ("bad_user_reference", "Administrator"))

	def test_a_forged_reference_is_refused(self):
		asha = make_user("p411.forge@example.com", ["Manufacturing User"])
		forged = core_tokens.sign(pair()[0], "adapter-t-1", frappe.local.site, asha, [])
		with self.assertRaises(command_rules.Rejected) as e:
			command_modes.run_as(cmd("user_initiated", forged), {"user": asha, "capabilities": []})
		self.assertEqual(e.exception.code, "bad_user_reference")

	def test_a_user_without_permission_is_refused_even_with_a_valid_token_and_reference(self):
		nobody = make_user("p411.nobody@example.com", ["Desk User"])
		with (
			mock.patch.object(command_modes, "approver", return_value="Administrator"),
			self.assertRaises(frappe.PermissionError),
		):
			command_modes.propose_work_order(
				cmd("user_initiated", self.ref(nobody)), {"user": nobody, "capabilities": ["commands:run"]}
			)

	def test_a_user_limited_to_another_company_cannot_have_a_work_order_made_in_the_default_company(self):
		"""Architecture 13.2, user permissions: a command from one user never touches the other company's documents."""
		other = "P420 Co"
		if not frappe.db.exists("Company", other):
			frappe.get_doc(
				{
					"doctype": "Company",
					"company_name": other,
					"abbr": "P420",
					"default_currency": "INR",
					"country": "India",
				}
			).insert(ignore_permissions=True)
		boss = make_user("p420.boss@example.com", ["Manufacturing Manager"])
		maker = make_user("p420.maker@example.com", ["Manufacturing User"])
		frappe.get_doc(
			{"doctype": "User Permission", "user": maker, "allow": "Company", "for_value": other}
		).insert(ignore_permissions=True)
		frappe.clear_cache(user=maker)
		before = frappe.db.count("Work Order")
		with settings({"sarathi_approver": boss}), self.assertRaises(frappe.PermissionError):
			command_modes.propose_work_order(
				cmd("user_initiated", self.ref(maker)), {"user": maker, "capabilities": ["commands:run"]}
			)
		frappe.db.rollback()
		self.assertEqual(frappe.db.count("Work Order"), before)

	@needs_books
	def test_a_permitted_user_gets_a_draft_work_order_assigned_to_the_approver(self):
		boss = make_user("p411.boss@example.com", ["Manufacturing Manager"])
		maker = make_user("p411.maker@example.com", ["Manufacturing User"])
		with settings({"sarathi_approver": boss}):
			out = command_modes.propose_work_order(
				cmd("user_initiated", self.ref(maker)), {"user": maker, "capabilities": ["commands:run"]}
			)
		self.assertEqual(out["document_type"], "Work Order")
		self.assertEqual(frappe.db.get_value("Work Order", out["document_name"], "docstatus"), 0)
		self.assertTrue(
			frappe.db.exists(
				"ToDo",
				{
					"reference_type": "Work Order",
					"reference_name": out["document_name"],
					"allocated_to": boss,
				},
			)
		)

	@needs_books
	def test_without_an_approver_the_command_is_rejected_and_nothing_stays(self):
		maker = make_user("p411.maker2@example.com", ["Manufacturing User"])
		before = frappe.db.count("Work Order")
		with (
			mock.patch.object(
				command_modes, "approver", side_effect=command_rules.Rejected("no_approver", "none")
			),
			self.assertRaises(command_rules.Rejected),
		):
			command_modes.propose_work_order(
				cmd("user_initiated", self.ref(maker)), {"user": maker, "capabilities": []}
			)
		frappe.db.rollback()
		self.assertEqual(frappe.db.count("Work Order"), before)

	def test_a_command_cannot_submit_a_money_stock_or_tax_document(self):
		doc = frappe._dict(doctype="Sales Invoice", name="X")
		frappe.flags.in_sarathi_command = True
		try:
			with self.assertRaises(frappe.ValidationError):
				command_modes.block_command_submit(doc)
		finally:
			frappe.flags.in_sarathi_command = False
		command_modes.block_command_submit(doc)  # a person submitting is not blocked

	def test_every_command_type_creates_a_document_type_the_policy_knows(self):
		creates = {"workorder.propose": "Work Order", "purchase_order.propose": "Purchase Order"}
		self.assertEqual(set(command_rules.SUPPORTED), set(creates))
		for ctype in command_rules.SUPPORTED:
			self.assertTrue(command_policy.covered(creates[ctype]), ctype)

	def test_an_item_without_a_default_bom_is_rejected_not_half_created(self):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": "P414-NOBOM",
				"item_group": "All Item Groups",
				"stock_uom": "Nos",
				"is_stock_item": 1,
				"gst_hsn_code": "85044090",
			}
		).insert(ignore_permissions=True)
		maker = make_user("p411.nobom@example.com", ["Manufacturing User"])
		raw = cmd("user_initiated", self.ref(maker), item_code="P414-NOBOM")
		with (
			mock.patch.object(command_modes, "approver", return_value="Administrator"),
			self.assertRaises(command_rules.Rejected) as e,
		):
			command_modes.propose_work_order(raw, {"user": maker, "capabilities": ["commands:run"]})
		self.assertEqual(e.exception.code, "no_bom")
