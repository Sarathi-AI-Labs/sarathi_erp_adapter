# SPDX-License-Identifier: GPL-3.0-only
"""Print Settings fixed on every site (story P1-13, architecture section 11.3a and the PDF rules).
Run: bench --site <site> run-tests --app sarathi_erp_adapter"""

import frappe
from frappe.tests import IntegrationTestCase

WANTED = {"pdf_generator": "PlutoPrint", "max_concurrent_bulk_exports": 1, "max_bulk_print_docs": 100}


def current():
	return {key: frappe.db.get_single_value("Print Settings", key) for key in WANTED}


def spoil(**values):
	for key, value in values.items():
		frappe.db.set_single_value("Print Settings", key, value)


class TestPrintSettings(IntegrationTestCase):
	def test_the_site_already_has_the_sarathi_print_settings_after_install_and_migrate(self):
		"""Read from the site as installed and migrated, before this test changes anything."""
		self.assertEqual(current(), WANTED)

	def test_after_migrate_puts_them_back_when_someone_changed_them(self):
		from sarathi_erp_adapter import install

		spoil(pdf_generator="chrome", max_concurrent_bulk_exports=5, max_bulk_print_docs=500)
		install.after_migrate()
		self.assertEqual(current(), WANTED)

	def test_after_install_sets_them_on_a_new_site(self):
		from sarathi_erp_adapter import install

		spoil(pdf_generator="chrome", max_concurrent_bulk_exports=5)
		install.after_install()
		self.assertEqual(current(), WANTED)

	def test_wkhtmltopdf_or_a_blank_generator_is_never_left_in_place(self):
		"""A blank value falls back to wkhtmltopdf in Frappe, so blank is as bad as choosing it."""
		from sarathi_erp_adapter import print_settings

		for bad in ("wkhtmltopdf", ""):
			spoil(pdf_generator=bad)
			print_settings.apply()
			self.assertEqual(frappe.db.get_single_value("Print Settings", "pdf_generator"), "PlutoPrint", bad)

	def test_applying_again_saves_nothing(self):
		from sarathi_erp_adapter import print_settings

		print_settings.apply()
		before = frappe.db.get_single_value("Print Settings", "modified")
		print_settings.apply()
		self.assertEqual(frappe.db.get_single_value("Print Settings", "modified"), before)

	def test_the_values_are_ones_frappe_accepts(self):
		meta = frappe.get_meta("Print Settings")
		self.assertIn("PlutoPrint", meta.get_field("pdf_generator").options.split("\n"))
		for key in ("max_concurrent_bulk_exports", "max_bulk_print_docs"):
			self.assertEqual(meta.get_field(key).fieldtype, "Int")
