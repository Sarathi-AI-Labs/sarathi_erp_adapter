# SPDX-License-Identifier: GPL-3.0-only
"""Story P7-07 on a bench: an Employee under 18 needs a recorded guardian consent (DPDP Act s.9), and under 14 is refused.
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_minors"""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_years, getdate, nowdate

from sarathi_erp_adapter import minors


def employee(years_old, **extra):
	dob = add_years(getdate(nowdate()), -years_old)
	return frappe._dict(
		{
			"doctype": "Employee",
			"date_of_birth": dob,
			"sarathi_guardian_consent": 0,
			"sarathi_guardian_consent_date": None,
			"sarathi_guardian_consent_ref": None,
			**extra,
		}
	)


CONSENT = {
	"sarathi_guardian_consent": 1,
	"sarathi_guardian_consent_date": nowdate(),
	"sarathi_guardian_consent_ref": "Parent letter 17",
}


class TestMinors(IntegrationTestCase):
	def test_the_fields_exist_after_apply_and_apply_is_idempotent(self):
		minors.apply()
		minors.apply()
		for name in (
			"sarathi_guardian_consent",
			"sarathi_guardian_consent_date",
			"sarathi_guardian_consent_ref",
		):
			self.assertTrue(frappe.db.exists("Custom Field", f"Employee-{name}"), name)
		self.assertEqual(
			frappe.db.count("Custom Field", {"dt": "Employee", "fieldname": "sarathi_guardian_consent"}), 1
		)

	def test_an_adult_needs_nothing(self):
		minors.validate(employee(18))
		minors.validate(employee(40))

	def test_the_day_before_the_18th_birthday_is_still_a_minor(self):
		dob = add_years(getdate(nowdate()), -18)
		almost = frappe._dict({"date_of_birth": frappe.utils.add_days(dob, 1), "sarathi_guardian_consent": 0})
		with self.assertRaises(frappe.ValidationError):
			minors.validate(almost)

	def test_a_teenager_without_consent_is_refused_with_the_reason(self):
		with self.assertRaises(frappe.ValidationError) as caught:
			minors.validate(employee(16))
		self.assertIn("guardian", str(caught.exception).lower())

	def test_consent_needs_the_tick_the_date_and_the_reference(self):
		for missing in (
			"sarathi_guardian_consent",
			"sarathi_guardian_consent_date",
			"sarathi_guardian_consent_ref",
		):
			with self.subTest(missing=missing), self.assertRaises(frappe.ValidationError):
				minors.validate(employee(16, **{**CONSENT, missing: None}))
		minors.validate(employee(16, **CONSENT))
		minors.validate(employee(14, **CONSENT))

	def test_a_child_under_14_is_refused_even_with_consent(self):
		with self.assertRaises(frappe.ValidationError) as caught:
			minors.validate(employee(13, **CONSENT))
		self.assertIn("14", str(caught.exception))

	def test_no_date_of_birth_is_left_to_frappes_own_mandatory_check(self):
		minors.validate(frappe._dict({"date_of_birth": None}))

	def test_saving_a_real_employee_under_18_without_consent_is_refused_by_the_hook(self):
		doc = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": "Minor Test",
				"gender": "Male",
				"date_of_birth": add_years(getdate(nowdate()), -16),
				"date_of_joining": nowdate(),
				"company": frappe.db.get_value("Company", {}, "name"),
			}
		)
		with self.assertRaises(frappe.ValidationError) as caught:
			doc.insert(ignore_permissions=True)
		self.assertIn("guardian", str(caught.exception).lower())
