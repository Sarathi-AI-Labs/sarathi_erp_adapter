# SPDX-License-Identifier: GPL-3.0-only
"""Dashboard access checks (P10-01). Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_dashboard_access"""

import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import dashboard_access
from sarathi_erp_adapter.dashboard_lock import product_change

GET = "frappe.desk.doctype.dashboard_chart.dashboard_chart.get"
STOCK, HR_ONLY = "p10.stock@example.com", "p10.employee@example.com"
ONE, TWO = "p10.one@example.com", "p10.two@example.com"


def person(email: str, *roles: str) -> str:
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0}
		).insert(ignore_permissions=True)
	user = frappe.get_doc("User", email)
	user.set("roles", [])
	user.add_roles(*roles)
	return email


def allow_only(user: str, doctype: str, name: str) -> str:
	return (
		frappe.get_doc({"doctype": "User Permission", "user": user, "allow": doctype, "for_value": name})
		.insert(ignore_permissions=True)
		.name
	)


def chart(name: str, **values) -> str:
	with product_change():
		return (
			frappe.get_doc({"doctype": "Dashboard Chart", "chart_name": name, "filters_json": "[]", **values})
			.insert(ignore_permissions=True)
			.name
		)


def call(path: str, user: str, /, **args):
	"""The way a request arrives: Frappe's own handler, so that the hooks apply."""
	from frappe.handler import execute_cmd

	before = frappe.local.form_dict
	frappe.set_user(user)
	frappe.local.request_cache.clear()
	frappe.local.form_dict = frappe._dict(args, cmd=path)
	try:
		return execute_cmd(path)
	finally:
		frappe.local.form_dict = before
		frappe.set_user("Administrator")


def total(answer) -> float:
	return sum(answer["datasets"][0]["values"])


# Each special chart: its method and its Dashboard Chart Source.
SOURCES = {
	"erpnext.accounts.dashboard_chart_source.account_balance_timeline.account_balance_timeline.get": "Account Balance Timeline",
	"erpnext.stock.dashboard_chart_source.warehouse_wise_stock_value.warehouse_wise_stock_value.get": "Warehouse wise Stock Value",
	"erpnext.stock.dashboard_chart_source.stock_value_by_item_group.stock_value_by_item_group.get": "Stock Value by Item Group",
	"hrms.hr.dashboard_chart_source.employees_by_age.employees_by_age.get_data": "Employees by Age",
	"hrms.hr.dashboard_chart_source.hiring_vs_attrition_count.hiring_vs_attrition_count.get_data": "Hiring vs Attrition Count",
}


class DashboardCase(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		company = frappe.get_all("Company", pluck="name", order_by="creation asc", limit=1)[0]
		tag = frappe.generate_hash(length=6)
		self.houses = [
			frappe.get_doc(
				{"doctype": "Warehouse", "warehouse_name": f"P10 {tag} {n}", "company": company}
			).insert()
			for n in (1, 2)
		]
		person(STOCK, "Stock User")
		person(HR_ONLY, "Employee")
		for email, house in zip((ONE, TWO), self.houses, strict=True):
			person(email, "Stock User")
			frappe.db.delete("User Permission", {"user": email})
			frappe.cache.hdel("user_permissions", email)
			allow_only(email, "Warehouse", house.name)
		self.chart = chart(
			f"P10 warehouses {tag}",
			chart_type="Group By",
			document_type="Warehouse",
			group_by_type="Count",
			group_by_based_on="company",
			type="Bar",
			filters_json=json.dumps([["Warehouse", "is_group", "=", 0]]),
		)
		self.tag = tag


class TestChartsFollowAccess(DashboardCase):
	"""Frappe, ERPNext and HRMS do this themselves today. These tests tell us if a new version stops doing it."""

	def test_a_chart_is_not_given_to_a_person_without_access(self):
		self.assertGreater(total(call(GET, STOCK, chart_name=self.chart)), 1)
		with self.assertRaises(frappe.PermissionError):
			call(GET, HR_ONLY, chart_name=self.chart)

	def test_two_people_with_different_limits_get_their_own_figures(self):
		self.assertGreater(total(call(GET, STOCK, chart_name=self.chart, refresh=1)), 1)
		self.assertEqual(total(call(GET, ONE, chart_name=self.chart)), 1)
		self.assertEqual(total(call(GET, TWO, chart_name=self.chart)), 1)

	def test_access_taken_away_or_given_counts_at_once(self):
		everything = total(call(GET, STOCK, chart_name=self.chart))
		person(STOCK, "Projects User")
		with self.assertRaises(frappe.PermissionError):
			call(GET, STOCK, chart_name=self.chart)
		self.assertEqual(total(call(GET, ONE, chart_name=self.chart)), 1)
		name = frappe.db.get_value("User Permission", {"user": ONE})
		frappe.delete_doc("User Permission", name, ignore_permissions=True)
		self.assertEqual(total(call(GET, ONE, chart_name=self.chart)), everything)

	def test_a_special_chart_shows_no_figures_to_a_person_without_access(self):
		for path, source in SOURCES.items():
			if path.partition(".")[0] not in frappe.get_installed_apps():
				continue
			company = self.houses[0].company
			filters = {"company": company, "from_date": "2026-01-01", "time_interval": "Monthly"}
			filters["account"] = frappe.db.get_value("Account", {"company": company, "is_group": 0})
			filters = json.dumps(filters)
			name = chart(
				f"P10 {source} {self.tag}",
				chart_type="Custom",
				source=source,
				type="Bar",
				filters_json=filters,
			)
			with self.subTest(source):
				try:
					answer = call(
						path, STOCK if path.startswith("hrms") else HR_ONLY, chart_name=name, filters=filters
					)
				except frappe.PermissionError:
					continue
				self.assertFalse(any(any(part["values"]) for part in answer["datasets"]))


class TestHeatmaps(DashboardCase):
	def setUp(self):
		super().setUp()
		self.values = {
			"chart_type": "Count",
			"document_type": "Warehouse",
			"based_on": "creation",
			"type": "Heatmap",
			"heatmap_year": str(frappe.utils.getdate().year),
			"filters_json": json.dumps([["Warehouse", "warehouse_name", "like", f"P10 {self.tag}%"]]),
		}
		self.saved = chart(f"P10 heat {self.tag}", **self.values)

	def ways(self):
		"""The saved chart, and one described in the request, in each form Frappe answers."""
		described = self.values
		yield {"chart_name": self.saved}
		yield {"chart_name": self.saved, "refresh": 1}
		yield {"chart": json.dumps(described), "no_cache": 1}
		yield {"chart": described, "no_cache": 1}

	def days(self, user, **args):
		return sum(call(GET, user, **args)["dataPoints"].values())

	def test_a_person_with_access_sees_it_as_before(self):
		for args in self.ways():
			with self.subTest(args):
				self.assertEqual(self.days(STOCK, **args), 2)

	def test_the_filters_and_the_year_asked_for_count(self):
		one = json.dumps([["Warehouse", "name", "=", self.houses[0].name]])
		self.assertEqual(self.days(STOCK, chart_name=self.saved, filters=one), 1)
		self.assertEqual(self.days(STOCK, chart_name=self.saved, heatmap_year="2001"), 0)

	def test_a_person_without_access_is_refused(self):
		for args in self.ways():
			with self.subTest(args), self.assertRaises(frappe.PermissionError):
				call(GET, HR_ONLY, **args)

	def test_a_person_with_limits_gets_only_their_own_records(self):
		for args in self.ways():
			with self.subTest(args):
				self.assertEqual(self.days(ONE, **args), 1)

	def test_a_field_above_the_persons_level_cannot_be_used(self):
		for field in ("city", "lft"):
			frappe.make_property_setter(
				{"doctype": "Warehouse", "fieldname": field, "property": "permlevel", "value": 5},
				is_system_generated=False,
			)
		frappe.clear_cache(doctype="Warehouse")
		self.addCleanup(frappe.clear_cache, doctype="Warehouse")
		added_up = {**self.values, "chart_type": "Sum", "value_based_on": "lft"}
		searched = {**self.values, "filters_json": json.dumps([["Warehouse", "city", "like", "%"]])}
		spread_by = {**self.values, "based_on": "lft"}
		for described in (added_up, searched, spread_by):
			with self.subTest(described), self.assertRaises(frappe.PermissionError):
				call(GET, STOCK, chart=json.dumps(described), no_cache=1)

	def test_a_chart_that_does_not_exist_is_refused_plainly(self):
		with self.assertRaises(frappe.DoesNotExistError):
			call(GET, STOCK, chart_name="P10 there is no such chart")
		nameless = {**self.values, "document_type": None}
		with self.assertRaises(frappe.ValidationError):
			call(GET, STOCK, chart=json.dumps(nameless), no_cache=1)

	def test_a_request_without_a_chart_is_refused_plainly(self):
		for args in (
			{},
			{"chart": ""},
			{"chart": "{}"},
			{"chart": "[1]"},
			{"chart": "x"},
			{"chart_name": ""},
		):
			with self.subTest(args), self.assertRaises(frappe.ValidationError):
				call(GET, STOCK, **args)

	def test_empty_filters_mean_the_charts_own(self):
		self.assertEqual(self.days(STOCK, chart_name=self.saved, filters=""), 2)

	def test_two_people_at_the_same_instant_both_get_their_figures(self):
		"""Frappe notes when a chart was read, in a job that many requests can trip over (seen with 25 people at once)."""
		from rq.exceptions import InvalidJobOperation

		name = chart(
			"P10 same instant",
			document_type="Warehouse",
			based_on="creation",
			type="Bar",
			chart_type="Count",
			timeseries=1,
			timespan="Last Year",
			time_interval="Monthly",
		)
		with patch("frappe.utils.dashboard.frappe.enqueue", side_effect=InvalidJobOperation("status")):
			answer = dashboard_access.chart_get(chart_name=name, refresh=1)
		self.assertIn("datasets", answer)
		self.assertFalse(frappe.flags.read_only)
