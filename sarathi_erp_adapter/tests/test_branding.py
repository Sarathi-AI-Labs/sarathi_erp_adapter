# SPDX-License-Identifier: GPL-3.0-only
"""Branding tests (story P1-07, architecture section 8.4): Sarathi AI ERP name, logo, favicon, splash, footer and the
non-affiliation sentence, set by idempotent code. Run: bench --site <site> run-tests --app sarathi_erp_adapter"""

import re
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

APP = "sarathi_erp_adapter"
PUBLIC = Path(frappe.get_app_path(APP)) / "public"
NON_AFFILIATION = (
	"ERPNext and Frappe are trademarks of Frappe Technologies Pvt. Ltd.; "
	"Sarathi AI Labs is not affiliated with or endorsed by Frappe."
)
WEBSITE = "Website Settings"


def website(field):
	return frappe.db.get_single_value(WEBSITE, field)


class TestBranding(IntegrationTestCase):
	def setUp(self):
		from sarathi_erp_adapter import branding

		branding.apply()

	def test_the_product_is_called_sarathi_erp(self):
		self.assertEqual(website("app_name"), "Sarathi AI ERP")
		self.assertEqual(frappe.db.get_single_value("System Settings", "app_name"), "Sarathi AI ERP")

	def test_logo_favicon_and_splash_are_sarathi_files_that_exist(self):
		for field in ("app_logo", "favicon", "splash_image"):
			url = website(field)
			self.assertTrue(url and url.startswith(f"/assets/{APP}/images/"), (field, url))
			self.assertTrue((PUBLIC / url.split(f"/assets/{APP}/", 1)[1]).is_file(), (field, url))
		self.assertEqual(frappe.db.get_single_value("Navbar Settings", "app_logo"), website("app_logo"))

	def test_the_footer_shows_the_trademark_and_non_affiliation_sentence_on_the_login_page_too(self):
		self.assertEqual(website("show_footer_on_login"), 1)
		self.assertIn(NON_AFFILIATION, website("footer_powered"))
		self.assertIn("Sarathi AI Labs", website("copyright"))

	def test_factual_built_on_erpnext_wording_is_allowed_but_no_frappe_mark_names_the_product(self):
		self.assertIn("built on ERPNext", website("footer_powered"))
		for field in ("app_name", "title_prefix", "copyright"):
			self.assertNotRegex(website(field) or "", re.compile(r"frappe|erpnext", re.I), field)
		for field in ("app_logo", "favicon", "splash_image"):
			self.assertNotRegex(website(field), re.compile(r"frappe|erpnext", re.I), field)

	def test_the_app_logo_hook_and_the_desk_script_point_at_real_files(self):
		hooks = frappe.get_hooks
		logo = hooks("app_logo_url", app_name=APP)[0]
		self.assertTrue((PUBLIC / logo.split(f"/assets/{APP}/", 1)[1]).is_file())
		for script in hooks("app_include_js", app_name=APP):
			self.assertTrue((PUBLIC / script.split(f"/assets/{APP}/", 1)[1]).is_file(), script)

	def test_applying_twice_changes_nothing(self):
		from sarathi_erp_adapter import branding

		before = {
			dt: frappe.db.get_value(dt, dt, "modified")
			for dt in (WEBSITE, "Navbar Settings", "System Settings")
		}
		branding.apply()
		after = {dt: frappe.db.get_value(dt, dt, "modified") for dt in before}
		self.assertEqual(before, after)

	def test_migrate_restores_the_branding_if_someone_changed_it(self):
		from sarathi_erp_adapter import install

		frappe.db.set_single_value(WEBSITE, "app_name", "Something Else")
		install.after_migrate()
		self.assertEqual(website("app_name"), "Sarathi AI ERP")

	def test_branding_can_be_applied_before_the_setup_wizard_has_filled_in_the_mandatory_settings(self):
		"""`bench new-site --install-app` runs after_install on a site whose System Settings has no language or time zone yet."""
		from sarathi_erp_adapter import branding

		frappe.db.set_single_value("System Settings", {"language": "", "time_zone": "", "app_name": "Frappe"})
		branding.apply()
		self.assertEqual(frappe.db.get_single_value("System Settings", "app_name"), "Sarathi AI ERP")
		self.assertFalse(frappe.db.get_single_value("System Settings", "language"))
