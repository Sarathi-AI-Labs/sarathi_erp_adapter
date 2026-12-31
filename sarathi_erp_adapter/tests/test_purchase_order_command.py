# SPDX-License-Identifier: GPL-3.0-only
"""Story P5-07 on a bench: `purchase_order.propose` makes a draft Purchase Order for the approver, and `demand_page` serves Core's
forecast its paged demand and stock. Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_purchase_order_command"""

import uuid
from datetime import timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate

from sarathi_erp_adapter import command_modes, command_policy, command_rules, core_auth, demand, service_user
from sarathi_erp_adapter.tests.on_plan import needs_books
from sarathi_erp_adapter.tests.test_command_modes import settings
from sarathi_erp_adapter.tests.test_core_auth import make_user, pair, purge_fixtures

ITEM, ITEM2, SUPPLIER = "P507-ITEM", "P507-ITEM2", "P507-SUPPLIER"
BOXED = "P825-BOXED"  # stocked in pieces, bought in boxes


def purge_orders():
	"""The drafts these tests make are committed by the assignment, so a rollback cannot take them back."""
	frappe.set_user("Administrator")
	for name in frappe.db.sql_list(
		"SELECT DISTINCT parent FROM `tabPurchase Order Item` WHERE item_code IN %s", ((ITEM, ITEM2, BOXED),)
	):
		doc = frappe.get_doc("Purchase Order", name)
		if doc.docstatus == 1:
			doc.cancel()
		frappe.delete_doc("Purchase Order", name, force=True, ignore_permissions=True)
	frappe.db.commit()


def cmd(item=ITEM, **payload):
	return {
		"command_id": str(uuid.uuid4()),
		"command_type": "purchase_order.propose",
		"command_version": 1,
		"tenant": frappe.local.site,
		"mode": "autonomous",
		"issued_at": "2026-12-19T09:00:00Z",
		"payload": {
			"proposal_id": str(uuid.uuid4()),
			"item_code": item,
			"quantity": "120",
			"required_by": add_days(nowdate(), 7),
			"requires_approval": True,
			"rationale": "Forecast demand for the next 4 weeks is 400.",
			**payload,
		},
	}


def make_item(code, supplier=None, lead=None):
	if not frappe.db.exists("Item", code):
		doc = {
			"doctype": "Item",
			"item_code": code,
			"item_group": "All Item Groups",
			"stock_uom": "Nos",
			"is_stock_item": 1,
			"is_purchase_item": 1,
			"gst_hsn_code": "85044090",
			"valuation_rate": 10,
		}
		if lead:
			doc["lead_time_days"] = lead
		if supplier:
			doc["item_defaults"] = [
				{
					"company": frappe.db.get_single_value("Global Defaults", "default_company"),
					"default_supplier": supplier,
				}
			]
		frappe.get_doc(doc).insert(ignore_permissions=True)


class TestPurchaseOrderCommand(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(purge_fixtures, frappe.utils.now_datetime())
		cls.addClassCleanup(purge_orders)

	def setUp(self):
		priv, _ = pair()
		core_auth.set_keys("adapter-t-1", priv, "core-t-1", pair()[1], "http://core.invalid")
		service_user.apply()
		self.addCleanup(frappe.set_user, "Administrator")
		if not frappe.db.exists("Supplier", SUPPLIER):
			group = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
			if not group:
				group = (
					frappe.get_doc(
						{
							"doctype": "Supplier Group",
							"supplier_group_name": "P507 Suppliers",
							"parent_supplier_group": "All Supplier Groups",
						}
					)
					.insert(ignore_permissions=True)
					.name
				)
			frappe.get_doc(
				{"doctype": "Supplier", "supplier_name": SUPPLIER, "supplier_group": group}
			).insert(ignore_permissions=True)
		make_item(ITEM, SUPPLIER)
		make_item(ITEM2)  # no default supplier
		self.service = command_policy.service_user(frappe.local.site)
		self.claims = {"user": self.service, "capabilities": ["commands:run"]}
		self.boss = make_user("p507.buyer@example.com", ["Purchase Manager", "Purchase User"])

	def run_command(self, raw):
		with settings(
			{"sarathi_autonomous_commands": ["purchase_order.propose"], "sarathi_approver": self.boss}
		):
			return command_modes.propose_purchase_order(raw, self.claims)

	def test_the_command_type_is_supported_and_the_policy_covers_what_it_creates(self):
		self.assertEqual(command_rules.SUPPORTED["purchase_order.propose"], frozenset({1}))
		self.assertTrue(
			command_policy.covered("Purchase Order") and command_policy.must_stay_draft("Purchase Order")
		)
		from sarathi_erp_adapter import command_api

		command_modes.install()
		self.assertIn(("purchase_order.propose", 1), command_api.HANDLERS)

	def test_the_service_user_may_create_but_not_submit_a_purchase_order(self):
		self.assertTrue(frappe.has_permission("Purchase Order", "create", user=self.service))
		self.assertFalse(frappe.has_permission("Purchase Order", "submit", user=self.service))
		self.assertFalse(frappe.has_permission("Purchase Invoice", "read", user=self.service))

	@needs_books
	def test_a_proposal_becomes_a_draft_purchase_order_assigned_to_the_approver(self):
		raw = cmd(supplier=SUPPLIER, warehouse=None)
		out = self.run_command(raw)
		po = frappe.get_doc("Purchase Order", out["document_name"])
		self.assertEqual((out["document_type"], po.docstatus, po.supplier), ("Purchase Order", 0, SUPPLIER))
		self.assertEqual([(i.item_code, float(i.qty)) for i in po.items], [(ITEM, 120.0)])
		self.assertEqual(str(po.items[0].schedule_date), str(getdate(raw["payload"]["required_by"])))
		self.assertTrue(
			frappe.db.exists(
				"ToDo",
				{"reference_type": "Purchase Order", "reference_name": po.name, "allocated_to": self.boss},
			)
		)
		self.assertEqual(frappe.session.user, "Administrator")  # the session is put back

	@needs_books
	def test_the_quantity_is_in_the_stock_unit_also_for_an_item_bought_in_boxes(self):
		"""Core counts pieces. Without naming the unit ERPNext takes the item's purchase unit, and 120 pieces become 120 boxes (P8-25)."""
		make_item(BOXED, SUPPLIER)
		if not frappe.db.exists("UOM", "Box"):
			frappe.get_doc({"doctype": "UOM", "uom_name": "Box"}).insert()
		item = frappe.get_doc("Item", BOXED)
		item.purchase_uom = "Box"
		item.set("uoms", [{"uom": "Nos", "conversion_factor": 1}, {"uom": "Box", "conversion_factor": 12}])
		item.save()
		out = self.run_command(cmd(BOXED, supplier=SUPPLIER))
		line = frappe.get_doc("Purchase Order", out["document_name"]).items[0]
		self.assertEqual((line.uom, line.qty, line.stock_qty), ("Nos", 120, 120))

	@needs_books
	def test_a_draft_made_by_core_carries_its_command_marker(self):
		raw = cmd(supplier=SUPPLIER)
		po = frappe.get_doc("Purchase Order", self.run_command(raw)["document_name"])
		self.assertEqual((int(po.sarathi_created_by_core), po.sarathi_command_id), (1, raw["command_id"]))

	@needs_books
	def test_a_command_refused_after_its_draft_was_inserted_leaves_no_draft_behind(self):
		from sarathi_erp_adapter import command_api

		command_modes.install()
		raw = cmd(supplier=SUPPLIER)
		count = lambda: frappe.db.count("Purchase Order Item", {"item_code": ITEM})  # noqa: E731
		before = count()
		with (
			settings(
				{"sarathi_autonomous_commands": ["purchase_order.propose"], "sarathi_approver": self.boss}
			),
			mock.patch.object(
				command_modes, "approver", side_effect=command_rules.Rejected("no_approver", "no approver")
			),
		):
			out = command_api.execute(raw, self.claims)
		self.assertEqual((out["status"], out["error"]["code"]), ("rejected", "no_approver"))
		self.assertEqual(count(), before)
		self.assertEqual(frappe.db.get_value("Sarathi Command Log", raw["command_id"], "status"), "Rejected")

	@needs_books
	def test_without_a_named_supplier_the_items_default_supplier_is_used(self):
		po = frappe.get_doc("Purchase Order", self.run_command(cmd())["document_name"])
		self.assertEqual(po.supplier, SUPPLIER)

	def test_without_any_supplier_the_command_is_rejected_and_nothing_stays(self):
		before = frappe.db.count("Purchase Order")
		with self.assertRaises(command_rules.Rejected) as e:
			self.run_command(cmd(ITEM2))
		frappe.db.rollback()
		self.assertEqual((e.exception.code, frappe.db.count("Purchase Order")), ("no_supplier", before))

	def test_an_unknown_supplier_or_item_is_rejected(self):
		for raw, code in (
			(cmd(supplier="No Such Supplier"), "no_supplier"),
			(cmd("NO-SUCH-ITEM"), "no_item"),
		):
			with self.assertRaises(command_rules.Rejected) as e:
				self.run_command(raw)
			self.assertEqual(e.exception.code, code)
		frappe.db.rollback()

	def test_a_bad_payload_is_rejected_before_anything_is_created(self):
		for bad in (
			{"quantity": "0"},
			{"quantity": "-3"},
			{"quantity": "abc"},
			{"required_by": "tomorrow"},
			{"item_code": ""},
		):
			with self.assertRaises(command_rules.Rejected) as e:
				self.run_command(cmd(**bad))
			self.assertEqual(e.exception.code, "bad_payload", bad)

	def test_the_command_is_off_unless_the_tenant_allowlists_it(self):
		with (
			settings({"sarathi_autonomous_commands": [], "sarathi_approver": self.boss}),
			self.assertRaises(command_rules.Rejected) as e,
		):
			command_modes.propose_purchase_order(cmd(), self.claims)
		self.assertEqual(e.exception.code, "not_allowed")

	def test_the_approver_for_a_purchase_order_is_a_purchase_manager_when_none_is_named(self):
		make_user("p507.maker@example.com", [command_modes.APPROVER_ROLE])  # a new site has none
		with settings({"sarathi_approver": None}):
			self.assertEqual(command_modes.approver("Purchase Manager"), self.boss)
			self.assertEqual(command_modes.approver(), command_modes.approver(command_modes.APPROVER_ROLE))

	@needs_books
	def test_the_buyer_can_approve_the_draft_which_a_command_could_not(self):
		po = frappe.get_doc("Purchase Order", self.run_command(cmd(supplier=SUPPLIER))["document_name"])
		frappe.set_user(self.boss)
		po = frappe.get_doc("Purchase Order", po.name)
		po.items[0].rate = po.items[0].rate or 25
		po.save()
		po.submit()
		self.assertEqual(frappe.db.get_value("Purchase Order", po.name, "docstatus"), 1)
		frappe.set_user("Administrator")
		frappe.flags.in_sarathi_command = True
		try:
			with self.assertRaises(frappe.ValidationError):
				command_modes.block_command_submit(frappe._dict(doctype="Purchase Order", name="X"))
		finally:
			frappe.flags.in_sarathi_command = False


class TestDemandPage(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(purge_fixtures, frappe.utils.now_datetime())

	def setUp(self):
		frappe.db.delete(
			"Stock Ledger Entry", {"voucher_no": ["like", "P507-%"]}
		)  # db_insert rows survive a failed run
		self.addCleanup(frappe.db.delete, "Stock Ledger Entry", {"voucher_no": ["like", "P507-%"]})

	def test_the_pure_helpers(self):
		self.assertEqual(demand.items_per_page(500, 26), 17)
		self.assertEqual(demand.items_per_page(10, 26), 1)  # always makes progress
		self.assertEqual(demand.decimal_string(5), "5")
		self.assertEqual(demand.decimal_string("12.50"), "12.5")
		self.assertEqual(demand.decimal_string(-4), "0")  # negative stock reads as none
		self.assertEqual(demand.decimal_string(None), "0")
		self.assertEqual(demand.decimal_string("1234567.1234567"), "1234567.123457")

	def test_a_person_token_or_a_missing_capability_never_opens_the_demand_read(self):
		with (
			mock.patch.object(core_auth, "bearer", return_value="x.y.z"),
			mock.patch.object(core_auth, "require_service", side_effect=frappe.PermissionError("no")),
			self.assertRaises(frappe.PermissionError),
		):
			demand.demand_page()

	def test_rows_are_weekly_outflows_in_pages_with_stock_and_a_cursor(self):
		make_item("P507-DEM1", SUPPLIER if frappe.db.exists("Supplier", SUPPLIER) else None, lead=9)
		make_item("P507-DEM2")
		company = frappe.db.get_single_value("Global Defaults", "default_company")
		warehouse = frappe.db.get_value("Warehouse", {"company": company, "is_group": 0}, "name")
		monday = getdate(nowdate()) - timedelta(days=getdate(nowdate()).weekday() + 14)
		for item in ("P507-DEM1", "P507-DEM2"):
			for offset, qty in ((0, 5), (2, 7), (7, 4)):  # two outflows in one week, one in the next
				frappe.get_doc(
					{
						"doctype": "Stock Ledger Entry",
						"item_code": item,
						"warehouse": warehouse,
						"company": company,
						"posting_date": monday + timedelta(days=offset),
						"posting_time": "10:00:00",
						"actual_qty": -qty,
						"voucher_type": "Delivery Note",
						"voucher_no": f"P507-DN-{item}-{offset}",
						"is_cancelled": 0,
						"qty_after_transaction": 0,
						"incoming_rate": 0,
						"valuation_rate": 1,
						"stock_uom": "Nos",
					}
				).db_insert()
		frappe.get_doc(
			{
				"doctype": "Stock Ledger Entry",
				"item_code": "P507-DEM1",
				"warehouse": warehouse,
				"company": company,
				"posting_date": monday,
				"posting_time": "09:00:00",
				"actual_qty": -99,
				"voucher_type": "Stock Entry",
				"voucher_no": "P507-SE-1",
				"is_cancelled": 0,
				"qty_after_transaction": 0,
				"incoming_rate": 0,
				"valuation_rate": 1,
				"stock_uom": "Nos",
			}
		).db_insert()  # a transfer or issue is not demand
		first = demand.page(None, 30, 26)  # 30 rows allow one item (27 rows) per page
		items = {r["item_code"] for r in first["rows"]}
		self.assertEqual(len(first["rows"]) <= 30, True)
		self.assertEqual(len(items & {"P507-DEM1", "P507-DEM2"}) <= 1, True)
		seen, cursor, guard = {}, None, 0
		while guard < 400:
			guard += 1
			got = demand.page(cursor, 30, 26)
			for row in got["rows"]:
				seen.setdefault(row["item_code"], []).append(row)
			cursor = got["next"]
			if cursor is None:
				break
		rows = seen["P507-DEM1"]
		weeks = {r["week_start"]: r["quantity"] for r in rows if r["kind"] == "demand"}
		self.assertEqual(
			weeks, {str(monday): "12", str(monday + timedelta(days=7)): "4"}
		)  # 5 + 7 in week one, 4 in week two; 99 ignored
		stock = [r for r in rows if r["kind"] == "stock"]
		self.assertEqual(len(stock), 1)
		self.assertEqual(stock[0]["lead_time_days"], 9)
		frappe.db.set_value("Item", "P507-DEM1", "min_order_qty", 0)
		self.addCleanup(frappe.db.set_value, "Item", "P507-DEM1", "min_order_qty", 0)
		none = [
			r
			for r in demand.page(None, 30, 26)["rows"]
			if r["kind"] == "stock" and r["item_code"] == "P507-DEM1"
		]
		self.assertNotIn("min_order_qty", none[0])  # an item with no minimum sends none
		frappe.db.set_value("Item", "P507-DEM1", "min_order_qty", 25)
		again = [
			r
			for r in demand.page(None, 30, 26)["rows"]
			if r["kind"] == "stock" and r["item_code"] == "P507-DEM1"
		]
		self.assertEqual(again[0]["min_order_qty"], "25")
		self.assertEqual(set(stock[0]) >= {"item_code", "on_hand", "on_order"}, True)

	def test_a_page_never_exceeds_the_limit_and_a_bad_limit_is_clamped(self):
		got = demand.page(None, 10_000, 26)
		self.assertLessEqual(len(got["rows"]), 5000)
		self.assertLessEqual(len(demand.page(None, -5, 26)["rows"]), 500)
