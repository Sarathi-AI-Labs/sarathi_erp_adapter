# SPDX-License-Identifier: GPL-3.0-only
"""Story P8-25 on a bench: the Sarathi AI icon, and the Reorder screen's suggestions and draft orders. Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_sarathi_ai"""

import json
from pathlib import Path
from unittest import mock

import frappe
import requests
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate

from sarathi_erp_adapter import capabilities, core_auth, sarathi_ai
from sarathi_erp_adapter.tests.on_plan import needs_books
from sarathi_erp_adapter.tests.test_assistant import Reply, claims_of
from sarathi_erp_adapter.tests.test_core_auth import make_user, pair

ITEM, BARE, SUPPLIER = "P825-ITEM", "P825-NO-SUPPLIER", "P825-SUPPLIER"
BUYER, CLERK = "p825.buyer@example.com", "p825.clerk@example.com"


def suggestion(code=ITEM, **more):
	return {
		"item_code": code,
		"quantity": "350",
		"expected_demand": "400",
		"on_hand": "50",
		"on_order": "0",
		"supplier": SUPPLIER,
		"required_by": add_days(nowdate(), 7),
		"history_weeks": 12,
		**more,
	}


def answer(*rows):
	return Reply(
		200,
		{
			"horizon_weeks": 4,
			"items": 2,
			"enough_stock": 1,
			"too_little_history": 0,
			"not_shown": 0,
			"suggestions": list(rows),
			"internal": "never",
		},
	)


class TestSarathiAI(IntegrationTestCase):
	def setUp(self):
		core_auth.set_keys("adapter-t-1", pair()[0], "core-t-1", pair()[1], "http://core.invalid:8080/")
		self.addCleanup(frappe.set_user, "Administrator")
		if not frappe.db.exists("UOM", "Box"):
			frappe.get_doc({"doctype": "UOM", "uom_name": "Box"}).insert()
		if not frappe.db.exists("Supplier", SUPPLIER):
			group = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
			frappe.get_doc(
				{"doctype": "Supplier", "supplier_name": SUPPLIER, "supplier_group": group}
			).insert()
		company = frappe.db.get_single_value("Global Defaults", "default_company")
		for code, supplier in ((ITEM, SUPPLIER), (BARE, None)):
			if not frappe.db.exists("Item", code):
				frappe.get_doc(
					{
						"doctype": "Item",
						"item_code": code,
						"item_name": f"{code} name",
						"item_group": "All Item Groups",
						"stock_uom": "Nos",
						"purchase_uom": "Box",
						"uoms": [{"uom": "Box", "conversion_factor": 12}],
						"is_stock_item": 1,
						"gst_hsn_code": "85044090",
						"valuation_rate": 10,
						"item_defaults": [{"company": company, "default_supplier": supplier}],
					}
				).insert()
		for name in frappe.get_all(
			"Purchase Order Item", {"item_code": ["in", (ITEM, BARE)]}, pluck="parent", distinct=True
		):  # the tests of a class share one transaction
			frappe.delete_doc("Purchase Order", name, force=True)
		make_user(BUYER, ["Purchase Manager", "Purchase User"])
		make_user(CLERK, ["Stock User"])

	def as_buyer(self):
		frappe.set_user(BUYER)

	# the icon

	def test_the_icon_opens_a_page_that_exists_and_its_picture_exists(self):
		(icon,) = frappe.get_hooks("add_to_apps_screen", app_name="sarathi_erp_adapter")
		self.assertEqual((icon["title"], icon["route"]), ("Sarathi AI", "/desk/sarathi-ai"))
		self.assertEqual(icon["name"], "sarathi_erp_adapter")
		picture = icon["logo"].removeprefix("/assets/sarathi_erp_adapter/")
		self.assertTrue(Path(frappe.get_app_path("sarathi_erp_adapter", "public", picture)).is_file())
		roles = {r.role for r in frappe.get_doc("Page", "sarathi-ai").roles}
		self.assertEqual(roles, {"Desk User"})

	def test_the_icon_is_there_only_with_core_and_for_people_who_use_the_desk(self):
		for user, seen in ((BUYER, True), (CLERK, True), ("Guest", False)):
			frappe.set_user(user)
			self.assertEqual(sarathi_ai.has_app_permission(), seen, user)
		frappe.set_user("Administrator")
		frappe.db.set_single_value(core_auth.SETTINGS, "core_url", "")
		self.as_buyer()
		self.assertFalse(sarathi_ai.has_app_permission())
		self.assertEqual(sarathi_ai.screens(), {"connected": False, "ask": False, "reorder": False})

	def test_the_reorder_screen_is_for_those_who_may_see_company_wide_numbers(self):
		self.as_buyer()
		self.assertEqual(sarathi_ai.screens(), {"connected": True, "ask": True, "reorder": True})
		frappe.set_user(CLERK)
		self.assertEqual(sarathi_ai.screens(), {"connected": True, "ask": True, "reorder": False})
		with (
			mock.patch.object(sarathi_ai.requests, "get") as get,
			self.assertRaises(frappe.PermissionError),
		):
			sarathi_ai.reorder_suggestions()
		get.assert_not_called()

	def test_a_buyer_limited_to_a_company_does_not_see_the_whole_companys_numbers(self):
		company = frappe.db.get_single_value("Global Defaults", "default_company")
		frappe.get_doc(
			{"doctype": "User Permission", "user": BUYER, "allow": "Company", "for_value": company}
		).insert()
		self.addCleanup(frappe.db.delete, "User Permission", {"user": BUYER})
		self.as_buyer()
		self.assertFalse(sarathi_ai.screens()["reorder"])

	# the suggestions

	@needs_books
	def test_the_suggestions_come_from_core_with_a_token_naming_the_person(self):
		self.as_buyer()
		with mock.patch.object(sarathi_ai.requests, "get", return_value=answer(suggestion())) as get:
			out = sarathi_ai.reorder_suggestions()
		self.assertEqual(
			get.call_args.args, ("http://core.invalid:8080/forecasting/replenishment/suggestions",)
		)
		claims = claims_of(get.call_args.kwargs["headers"]["Authorization"].removeprefix("Bearer "))
		self.assertEqual((claims["user"], claims["tenant"]), (BUYER, frappe.local.site))
		self.assertLessEqual({"forecasting:read", capabilities.TENANT_WIDE}, set(claims["capabilities"]))
		(row,) = out["suggestions"]
		self.assertEqual((row["item_name"], row["unit"], row["draft"]), ("P825-ITEM name", "Nos", None))
		self.assertTrue(out["can_order"])
		self.assertNotIn("internal", out)
		self.assertNotIn("history_weeks", row)

	@needs_books
	def test_an_item_the_person_may_not_open_is_left_out(self):
		frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": BUYER,
				"allow": "Item",
				"for_value": BARE,
				"apply_to_all_doctypes": 1,
			}
		).insert()
		self.addCleanup(frappe.db.delete, "User Permission", {"user": BUYER})
		self.as_buyer()
		with mock.patch.object(
			sarathi_ai.requests, "get", return_value=answer(suggestion(), suggestion(BARE))
		):
			out = sarathi_ai.reorder_suggestions()
		self.assertEqual([r["item_code"] for r in out["suggestions"]], [BARE])

	def test_core_failures_are_plain_messages_that_leak_nothing(self):
		self.as_buyer()
		effects = [requests.ConnectionError("core.invalid secret"), Reply(200, ["no"])]
		effects += [Reply(code, {"detail": "secret"}) for code in (403, 413, 429, 502, 503, 504)]
		for effect in effects:
			kw = {"side_effect": effect} if isinstance(effect, Exception) else {"return_value": effect}
			with (
				mock.patch.object(sarathi_ai.requests, "get", **kw),
				self.assertRaises(frappe.ValidationError) as e,
			):
				sarathi_ai.reorder_suggestions()
			self.assertNotIn("secret", str(e.exception))
			self.assertNotIn("core.invalid", str(e.exception))

	# the draft order

	@needs_books
	def test_the_button_makes_one_draft_in_the_stock_unit_as_the_person(self):
		self.as_buyer()
		made = sarathi_ai.make_draft_order(ITEM, 350, add_days(nowdate(), 7))
		order = frappe.get_doc("Purchase Order", made["name"])
		line = order.items[0]
		self.assertEqual((made["existing"], order.docstatus, order.owner), (False, 0, BUYER))
		self.assertEqual((order.supplier, line.item_code), (SUPPLIER, ITEM))
		# the item is bought in boxes of 12; 350 pieces must stay 350 pieces
		self.assertEqual((line.uom, line.qty, line.stock_qty), ("Nos", 350, 350))
		again = sarathi_ai.make_draft_order(ITEM, 350)
		self.assertEqual(again, {"name": made["name"], "existing": True})
		with mock.patch.object(sarathi_ai.requests, "get", return_value=answer(suggestion())):
			(row,) = sarathi_ai.reorder_suggestions()["suggestions"]
		self.assertEqual(row["draft"], made["name"])

	@needs_books
	def test_a_date_that_has_passed_becomes_today(self):
		self.as_buyer()
		made = sarathi_ai.make_draft_order(ITEM, 5, add_days(nowdate(), -3))
		order = frappe.get_doc("Purchase Order", made["name"])
		self.assertEqual(getdate(order.items[0].schedule_date), getdate())

	@needs_books
	def test_an_item_without_a_supplier_asks_for_one(self):
		self.as_buyer()
		with self.assertRaisesRegex(frappe.ValidationError, "Choose a supplier"):
			sarathi_ai.make_draft_order(BARE, 5)
		made = sarathi_ai.make_draft_order(BARE, 5, supplier=SUPPLIER)
		self.assertEqual(frappe.db.get_value("Purchase Order", made["name"], "supplier"), SUPPLIER)

	@needs_books
	def test_bad_quantities_and_people_who_may_not_buy_are_refused(self):
		self.as_buyer()
		for bad in (0, -1, float("nan"), float("inf")):
			with self.assertRaises(frappe.ValidationError):
				sarathi_ai.make_draft_order(ITEM, bad)
		with self.assertRaises(TypeError):  # Frappe checks the declared type of a whitelisted method
			sarathi_ai.make_draft_order(ITEM, "abc")
		frappe.set_user(CLERK)
		with self.assertRaises(frappe.PermissionError):
			sarathi_ai.make_draft_order(ITEM, 5)

	def test_nothing_here_is_open_to_guests(self):
		for method in (sarathi_ai.screens, sarathi_ai.reorder_suggestions, sarathi_ai.make_draft_order):
			self.assertIn(method, frappe.whitelisted)
			self.assertNotIn(method, frappe.guest_methods)
