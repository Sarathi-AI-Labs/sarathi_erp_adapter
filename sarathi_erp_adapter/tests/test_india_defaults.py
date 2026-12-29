# SPDX-License-Identifier: GPL-3.0-only
"""Story P7-04 on a bench: a new site starts with Indian defaults, and `check()` proves it.
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_india_defaults"""

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import india_defaults

FIELDS = ("country", "time_zone", "number_format", "date_format")


class TestIndiaDefaults(IntegrationTestCase):
	def setUp(self):
		self.before = {f: frappe.db.get_single_value("System Settings", f) for f in FIELDS}
		self.addCleanup(self.restore)

	def restore(self):
		doc = frappe.get_single("System Settings")
		doc.update(self.before)
		doc.flags.ignore_mandatory = True
		doc.save(ignore_permissions=True)

	def test_the_wanted_values_are_the_indian_ones(self):
		self.assertEqual(
			india_defaults.WANTED["System Settings"],
			{
				"country": "India",
				"time_zone": "Asia/Kolkata",
				"number_format": "#,##,###.##",
				"date_format": "dd-mm-yyyy",
			},
		)
		self.assertEqual(india_defaults.CURRENCY, "INR")
		self.assertEqual(india_defaults.FISCAL_YEAR_START, (4, 1))

	def test_apply_sets_them_and_check_then_reports_no_problem(self):
		doc = frappe.get_single("System Settings")
		doc.update({"time_zone": "UTC", "number_format": "#,###.##", "date_format": "mm-dd-yyyy"})
		doc.flags.ignore_mandatory = True
		doc.save(ignore_permissions=True)
		self.assertTrue(any("time_zone" in p for p in india_defaults.check()))
		india_defaults.apply()
		self.assertEqual(india_defaults.check(), [])
		self.assertEqual(frappe.db.get_single_value("System Settings", "number_format"), "#,##,###.##")

	def test_check_names_each_wrong_setting(self):
		doc = frappe.get_single("System Settings")
		doc.update({"number_format": "#,###.##", "date_format": "yyyy-mm-dd"})
		doc.flags.ignore_mandatory = True
		doc.save(ignore_permissions=True)
		problems = " ".join(india_defaults.check())
		self.assertIn("number_format", problems)
		self.assertIn("date_format", problems)

	def test_a_fiscal_year_that_does_not_start_on_1_april_is_reported(self):
		self.assertEqual([p for p in india_defaults.check() if "Fiscal Year" in p], [])
		fy = frappe.get_doc(
			{
				"doctype": "Fiscal Year",
				"year": "ZZ-TEST-CY",
				"year_start_date": "2031-01-01",
				"year_end_date": "2031-12-31",
			}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "Fiscal Year", fy.name, force=True, ignore_permissions=True)
		self.assertTrue(any("Fiscal Year" in p and "ZZ-TEST-CY" in p for p in india_defaults.check()))

	def test_the_company_currency_is_inr(self):
		self.assertEqual([p for p in india_defaults.check() if "currency" in p.lower()], [])

	def test_verify_passes_when_right_and_raises_naming_the_problem_when_not(self):
		india_defaults.apply()
		india_defaults.verify()
		frappe.db.set_single_value("System Settings", "time_zone", "UTC")
		with self.assertRaises(frappe.ValidationError) as caught:
			india_defaults.verify()
		self.assertIn("time_zone", str(caught.exception))
