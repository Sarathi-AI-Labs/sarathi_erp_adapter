# SPDX-License-Identifier: GPL-3.0-only
"""Cleaning a staging copy (story P2-10, architecture section 12.4). These tests run on the development site, so they
never clean it: they prove the masks, the field discovery and the refusal. The real clean of a restored copy, checked
against a full database dump, is the hub's `make sanitize-check`.
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_staging"""

import re

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import staging

PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


class TestMasks(IntegrationTestCase):
	def setUp(self):
		self.m = staging.Masker("test-salt")

	def test_masks_are_deterministic_within_a_run_and_differ_between_runs(self):
		self.assertEqual(self.m.party("Ramesh Traders"), self.m.party("ramesh traders "))
		self.assertNotEqual(self.m.party("Ramesh Traders"), staging.Masker("other").party("Ramesh Traders"))
		self.assertNotIn("Ramesh", self.m.party("Ramesh Traders"))

	def test_a_mask_is_never_masked_again(self):
		# ERPNext copies a renamed Customer's new name into customer_name (Customer.after_rename); masking that field
		# afterwards must leave it equal to the record's name.
		once = self.m.mask("party", "Ramesh Traders")
		self.assertEqual(self.m.mask("party", once), once)
		self.assertEqual(self.m.mask("email", self.m.mask("email", "a@b.in")), self.m.email("a@b.in"))

	def test_each_kind_keeps_its_shape(self):
		self.assertRegex(self.m.email("Ramesh@Example.com"), r"^[0-9a-f]{12}@example\.invalid$")
		self.assertRegex(self.m.phone("+91 98200 11111"), r"^\+91 9\d{9}$")
		self.assertRegex(self.m.aadhaar("2345 6789 0123"), r"^9\d{11}$")
		self.assertRegex(self.m.ifsc("HDFC0001234"), r"^HDFC0\d{6}$")
		self.assertEqual(len(self.m.bank("50100012345678")), 14)
		pan = self.m.pan("ABCPE1234F")
		self.assertRegex(pan, PAN)
		self.assertEqual(pan[3], "P", "the holder type is kept")
		self.assertNotEqual(pan, "ABCPE1234F")

	def test_a_masked_gstin_keeps_its_state_and_a_valid_check_character_and_hides_the_pan(self):
		real = "27ABCPE1234F1Z" + staging.gstin_check_char("27ABCPE1234F1Z")
		masked = self.m.gstin(real)
		self.assertEqual(masked[:2], "27")
		self.assertEqual(masked[2:12], self.m.pan("ABCPE1234F"), "the PAN inside matches the masked PAN")
		self.assertEqual(masked[14], staging.gstin_check_char(masked[:14]))
		self.assertNotIn("ABCPE1234F", masked)

	def test_the_gstin_check_character_matches_a_published_example(self):
		# 27AAPFU0939F1ZV is the GSTIN format example published by the GST Network.
		self.assertEqual(staging.gstin_check_char("27AAPFU0939F1Z"), "V")

	def test_salary_factors_are_per_employee_and_bounded(self):
		f = self.m.factor("HR-EMP-0001")
		self.assertEqual(f, self.m.factor("HR-EMP-0001"))
		self.assertTrue(0.6 <= f <= 1.4)


class TestDiscovery(IntegrationTestCase):
	def test_field_kinds_follow_the_names_and_only_text_fields_are_masked(self):
		self.assertEqual(staging.field_kind("mobile_no", "Data"), "phone")
		self.assertEqual(staging.field_kind("billing_address_gstin", "Data"), "gstin")
		self.assertEqual(staging.field_kind("aadhaar_number", "Data"), "aadhaar")
		self.assertIsNone(
			staging.field_kind("customer", "Link"), "links are renamed with their record, not masked"
		)
		self.assertIsNone(
			staging.field_kind("account_name", "Data"), "the chart of accounts is not personal data"
		)

	def test_copies_of_a_name_in_usernames_link_titles_and_contact_companies_are_found(self):
		# Found by make sanitize-check: Frappe derives User.username from the first name, and Contact.company_name
		# and Dynamic Link.link_title keep the party's name.
		self.assertEqual(staging.field_kind("username", "Data"), "username")
		self.assertEqual(staging.field_kind("link_title", "Read Only"), "party")
		self.assertEqual(staging.field_kind("company_name", "Data", "Contact"), "party")
		self.assertIsNone(
			staging.field_kind("company_name", "Data", "Company"), "the tenant's own company stays"
		)
		found = {(dt, f) for dt, f, _ in staging.personal_fields()}
		for pair in [("User", "username"), ("Dynamic Link", "link_title"), ("Contact", "company_name")]:
			self.assertIn(pair, found)
		self.assertRegex(staging.Masker("s").username("ramesh"), r"^user_[0-9a-f]{10}$")

	def test_the_installed_apps_personal_fields_are_found(self):
		found = {(dt, f) for dt, f, _ in staging.personal_fields()}
		for pair in [
			("Customer", "customer_name"),
			("Customer", "pan"),
			("Contact", "first_name"),
			("Contact Phone", "phone"),
			("Contact Email", "email_id"),
			("Address", "address_line1"),
			("Address", "gstin"),
			("Bank Account", "bank_account_no"),
			("Sales Invoice", "customer_name"),
			("Sales Invoice", "contact_mobile"),
			("Sales Invoice", "address_display"),
		]:
			self.assertIn(pair, found)
		if frappe.db.table_exists("Employee") and frappe.get_meta("Employee").has_field("pan_number"):
			self.assertIn(("Employee", "pan_number"), found)

	def test_plain_secret_fields_are_found_and_passwords_are_not_listed_twice(self):
		found = set(staging.secret_fields())
		self.assertIn(("User", "api_key"), found)
		self.assertNotIn(("User", "api_secret"), found, "a Password field: its value is in __Auth")


class TestRefusal(IntegrationTestCase):
	def test_a_site_that_is_not_a_paused_staging_copy_is_refused_and_untouched(self):
		before = frappe.db.count("Customer"), frappe.db.sql("select count(*) from `__Auth`")[0][0]
		with self.assertRaises(staging.Refused) as caught:
			staging.sanitize("x")
		self.assertIn("sarathi_staging", str(caught.exception))
		self.assertEqual(
			(frappe.db.count("Customer"), frappe.db.sql("select count(*) from `__Auth`")[0][0]), before
		)

	def test_every_flag_is_required(self):
		full = {f: 1 for f in staging.REQUIRED_FLAGS}
		self.assertEqual(staging.missing_flags(full), [])
		for flag in staging.REQUIRED_FLAGS:
			self.assertEqual(staging.missing_flags({**full, flag: 0}), [flag])


class TestCoreDisconnect(IntegrationTestCase):
	def test_a_staging_copy_forgets_production_cores_address_and_keys_and_its_adapter_logs_are_deleted(self):
		from sarathi_erp_adapter import core_auth
		from sarathi_erp_adapter.tests.test_core_auth import pair

		priv, _ = pair()
		core_auth.set_keys("adapter-prod-1", priv, "core-prod-1", pair()[1], "https://core.prod.example")
		self.addCleanup(core_auth.set_keys, "adapter-t-1", priv, "core-t-1", pair()[1], "http://core.invalid")
		report = staging.disconnect_core()
		self.assertEqual(report, {"Core connection fields emptied": 4})
		for field in staging.CORE_CONNECTION_FIELDS:
			self.assertFalse(frappe.db.get_single_value(core_auth.SETTINGS, field), field)
		for doctype in (
			"Sarathi Outbox Event",
			"Sarathi Command Log",
			"Sarathi Token Seen",
			"Sarathi Reconciliation Report",
		):
			self.assertIn(doctype, staging.DELETED_TABLES)
