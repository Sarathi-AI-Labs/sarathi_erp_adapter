# SPDX-License-Identifier: GPL-3.0-only
"""The five team pages (P10-05). Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_team_dashboards"""

import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, add_to_date, now_datetime, today

from sarathi_erp_adapter import team_dashboards as pages
from sarathi_erp_adapter import teams
from sarathi_erp_adapter.dashboard_lock import product_change
from sarathi_erp_adapter.tests.test_dashboard_access import GET, allow_only, call, person

RESULT = "frappe.desk.doctype.number_card.number_card.get_result"
PAGE = "frappe.desk.desktop.get_desktop_page"


def viewer(key: str) -> str:
	return person(f"p10.view.{key}@example.com", *teams.roles_for(key, teams.VIEW))


def filters_of(doc) -> str:
	"""What the browser sends: the fixed filters and those with today's date."""
	moving = json.loads((doc.dynamic_filters_json or "[]").replace(pages.TODAY, today()))
	return json.dumps(json.loads(doc.filters_json or "[]") + moving)


def number(key: str, user: str) -> float:
	doc = frappe.get_doc("Number Card", pages.record_name(pages.CARDS[key].label))
	if doc.type == "Custom":
		return call(doc.method, user)["value"]
	return call(RESULT, user, doc=doc.as_json(), filters=filters_of(doc))


def bars(key: str, user: str) -> dict:
	doc = frappe.get_doc("Dashboard Chart", pages.record_name(pages.CHARTS[key].label))
	answer = call(GET, user, chart_name=doc.name, filters=filters_of(doc))
	return dict(zip(answer["labels"], answer["datasets"][0]["values"], strict=True)) if answer else {}


def quick(doctype: str, submitted: int = 0, **values):
	"""A record without ERPNext's checks: these tests are about reading figures, not about making documents."""
	doc = frappe.get_doc({"doctype": doctype, **values})
	doc.name = f"P10-{frappe.generate_hash(length=12)}"
	doc.docstatus = submitted
	doc.db_insert()
	return doc


class TestTeamDashboards(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")

	def tearDown(self):
		frappe.set_user("Administrator")

	def grows(self, key: str, user: str, by: float, make) -> None:
		before = number(key, user)
		make()
		self.assertEqual(number(key, user) - before, by, key)

	def test_every_figure_opens_for_its_team_and_the_owner(self):
		for key in teams.available():
			cards, charts = pages.figures_of(key)
			self.assertTrue(cards and charts, key)
			for user in (viewer(key), viewer("owner")):
				for name in cards:
					with self.subTest(team=key, card=name, user=user):
						self.assertGreaterEqual(number(name, user), 0)
				for name in charts:
					with self.subTest(team=key, chart=name, user=user):
						bars(name, user)

	def test_other_teams_are_refused_every_figure_and_page(self):
		for key in teams.available():
			for other in teams.available():
				if other in ("owner", key):
					continue
				user = viewer(other)
				cards, charts = pages.figures_of(key)
				for name, get, table in [(c, number, pages.CARDS) for c in cards] + [
					(c, bars, pages.CHARTS) for c in charts
				]:
					if table[name].doctype in teams.reads_of(other):
						continue
					with self.subTest(figure=name, by=other):
						self.assertRaises(frappe.PermissionError, get, name, user)
				with self.subTest(page=key, by=other):
					self.assertFalse(self.sees(key, user))

	def sees(self, key: str, user: str) -> bool:
		from frappe.desk.desktop import get_workspaces

		frappe.set_user(user)
		try:
			return pages.record_name(teams.TEAMS[key].label) in {p["name"] for p in get_workspaces()["pages"]}
		finally:
			frappe.set_user("Administrator")

	def test_a_person_sees_their_teams_page_with_all_its_figures(self):
		for key in teams.available():
			user, name = viewer(key), pages.record_name(teams.TEAMS[key].label)
			with self.subTest(team=key):
				self.assertTrue(self.sees(key, user))
				answer = call(PAGE, user, page=json.dumps({"name": name, "title": name, "public": 1}))
				cards, charts = pages.figures_of(key)
				self.assertEqual(len(answer["number_cards"]["items"]), len(cards))
				self.assertEqual(len(answer["charts"]["items"]), len(charts))

	def test_work_orders_are_counted_by_their_state(self):
		user, company = viewer("production"), frappe.db.get_value("Company", {}, "name")
		order = lambda **v: quick(  # noqa: E731
			"Work Order", 1, company=company, qty=5, **{"status": "In Process", **v}
		)
		yesterday, tonight = add_days(today(), -2), f"{today()} 23:00:00"
		self.grows("orders_open", user, 1, lambda: order(planned_end_date=add_days(today(), 9)))
		self.grows("orders_open", user, 0, lambda: order(status="Completed"))
		self.grows("orders_late", user, 1, lambda: order(planned_end_date=yesterday))
		self.grows("orders_late", user, 0, lambda: order(planned_end_date=tonight))
		self.grows("orders_today", user, 1, lambda: order(planned_end_date=tonight))
		done = {"status": "Completed", "actual_end_date": now_datetime()}
		self.grows("orders_finished", user, 1, lambda: order(**done))
		long_ago = add_to_date(now_datetime(), days=-20)
		self.grows("orders_finished", user, 0, lambda: order(status="Completed", actual_end_date=long_ago))

	def test_short_of_material_counts_orders_not_rows(self):
		user = viewer("production")
		warehouse = frappe.get_all("Warehouse", {"is_group": 0}, pluck="name")[0]
		quick("Bin", item_code="P10-A", warehouse=warehouse, actual_qty=10)

		def order(*rows, status="Not Started"):
			doc = quick("Work Order", 1, status=status, qty=1)
			for item, needed, moved in rows:
				quick(
					"Work Order Item",
					parent=doc.name,
					parenttype="Work Order",
					parentfield="required_items",
					item_code=item,
					source_warehouse=warehouse,
					required_qty=needed,
					transferred_qty=moved,
					consumed_qty=moved,
				)

		self.grows("orders_short", user, 0, lambda: order(("P10-A", 10, 0)))
		self.grows("orders_short", user, 1, lambda: order(("P10-A", 11, 0), ("P10-B", 1, 0)))
		self.grows("orders_short", user, 0, lambda: order(("P10-A", 15, 5)))
		self.grows("orders_short", user, 0, lambda: order(("P10-B", 4, 4)))
		self.grows("orders_short", user, 0, lambda: order(("P10-B", 4, 0), status="Completed"))

	def test_stock_figures_follow_a_persons_warehouses(self):
		one, two = frappe.get_all("Warehouse", {"is_group": 0}, pluck="name", limit=2)
		quick("Bin", item_code="P10-C", warehouse=one, actual_qty=1, projected_qty=1, stock_value=700)
		quick("Bin", item_code="P10-C", warehouse=two, actual_qty=1, projected_qty=1, stock_value=50)
		everything = number("stock_value", viewer("stock"))
		limited = person("p10.view.one@example.com", *teams.roles_for("stock", teams.VIEW))
		allow_only(limited, "Warehouse", one)
		mine = frappe.db.get_value("Bin", {"warehouse": one}, [{"SUM": "stock_value"}])
		self.assertEqual(number("stock_value", limited), mine)
		self.assertLess(number("stock_value", limited), everything)
		self.assertEqual(set(bars("value_by_warehouse", limited)), {one})

		def level(warehouse, wanted):
			quick(
				"Item Reorder",
				parent="P10-C",
				parenttype="Item",
				parentfield="reorder_levels",
				warehouse=warehouse,
				warehouse_reorder_level=wanted,
			)

		self.grows("below_reorder", limited, 0, lambda: level(two, 5))
		self.grows("below_reorder", limited, 0, lambda: level(one, 1))
		self.grows("below_reorder", limited, 1, lambda: level(one, 5))

	def test_money(self):
		owner, company = viewer("owner"), frappe.db.get_value("Company", {}, "name")
		bill = lambda **v: quick(  # noqa: E731
			"Sales Invoice",
			**{
				"submitted": 1,
				"company": company,
				"customer": "P10 customer",
				"posting_date": today(),
				"due_date": add_days(today(), -1),
				"base_net_total": 100,
				"outstanding_amount": 118,
				**v,
			},
		)
		buyer = quick("Customer", customer_name="P10 customer")
		frappe.db.set_value("Customer", buyer.name, "name", "P10 customer")
		self.grows("sales_month", owner, 100, bill)
		self.grows("sales_month", owner, 0, lambda: bill(submitted=0))
		self.grows("sales_month", owner, 0, lambda: bill(posting_date=add_days(today(), -62)))
		self.grows("to_collect", owner, 118, bill)
		self.grows("to_collect", owner, 0, lambda: bill(outstanding_amount=0))
		self.assertGreaterEqual(bars("overdue", owner)["P10 customer"], 118)
		before = bars("overdue", owner)["P10 customer"]
		bill(due_date=today())
		self.assertEqual(bars("overdue", owner)["P10 customer"], before)

	def test_leave(self):
		if "hr" not in teams.available():
			self.skipTest("Frappe HR is not installed")
		user = viewer("hr")
		leave = lambda start, end, on=1, status="Approved": quick(  # noqa: E731
			"Leave Application",
			on,
			status=status,
			from_date=add_days(today(), start),
			to_date=add_days(today(), end),
		)
		self.grows("on_leave", user, 1, lambda: leave(-1, 1))
		self.grows("on_leave", user, 1, lambda: leave(0, 0))
		self.grows("on_leave", user, 0, lambda: leave(1, 2))
		self.grows("on_leave", user, 0, lambda: leave(0, 0, status="Rejected"))
		self.grows("leave_open", user, 1, lambda: leave(1, 2, on=0, status="Open"))

	def test_without_an_app_or_module_its_figures_and_page_go_and_come_back(self):
		if "production" not in teams.available():
			self.assertEqual(frappe.db.get_value("Workspace", "Sarathi Production", "is_hidden"), 1)
			self.skipTest("this plan has no manufacturing")
		name = pages.record_name("Production")
		hidden = lambda: frappe.db.get_value("Workspace", name, "is_hidden")  # noqa: E731
		with patch.object(teams, "available", return_value=["owner", "stock", "marketing"]):
			pages.apply()
			self.assertEqual(hidden(), 1)
			self.assertNotIn("orders_open", pages.figures_of("owner")[0])
			self.assertNotIn("on_leave", pages.figures_of("owner")[0])
			rows = frappe.get_doc("Workspace", pages.record_name("Owner")).number_cards
			self.assertNotIn(pages.record_name("Open Work Orders"), [r.number_card_name for r in rows])
		pages.apply()
		self.assertEqual(hidden(), 0)

	def test_at_most_six_numbers_and_three_charts(self):
		for key, page in pages.PAGES.items():
			self.assertLessEqual(len(page.cards), 6, key)
			self.assertLessEqual(len(page.charts), 3, key)

	def test_setup_twice_changes_nothing_and_puts_a_change_back(self):
		kinds = ("Number Card", "Dashboard Chart", "Workspace")
		ours = {"name": ("like", "Sarathi %")}
		look = lambda: [  # noqa: E731
			frappe.get_all(d, ours, ["name", "modified"], order_by="name") for d in kinds
		]
		pages.apply()
		before = look()
		pages.apply()
		self.assertEqual(look(), before)
		card = pages.record_name("Stock Value")
		frappe.db.set_value("Number Card", card, "label", "Something else")
		pages.apply()
		self.assertEqual(frappe.db.get_value("Number Card", card, "label"), "Stock Value")

	def test_team_pages_are_locked_and_other_pages_are_not(self):
		page = frappe.get_doc("Workspace", pages.record_name("Stock"))
		page.append("roles", {"role": "Sarathi Marketing View"})
		self.assertRaises(frappe.PermissionError, page.save)
		self.assertRaises(frappe.PermissionError, frappe.delete_doc, "Workspace", page.name)
		self.assertRaises(frappe.PermissionError, page.reload().number_cards[0].delete)
		layer = {"doctype": "Custom Workspace", "workspace": page.name, "visibility": "Hidden"}
		self.assertRaises(frappe.PermissionError, frappe.get_doc(layer).insert)
		own = {
			"doctype": "Workspace",
			"label": "P10 own page",
			"title": "P10 own page",
			"content": "[]",
			"module": "Desk",
		}
		private = frappe.get_doc({**own, "for_user": "Administrator", "public": 0}).insert()
		private.icon = "users"
		private.save()
		private.delete()
		with product_change():
			frappe.get_doc("Workspace", pages.record_name("Stock")).save()
