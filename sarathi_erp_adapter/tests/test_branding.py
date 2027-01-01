# SPDX-License-Identifier: GPL-3.0-only
"""Branding tests (story P1-07, architecture section 8.4): Sarathi Business Cloud name, logo, favicon, splash, footer and the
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

	def test_the_product_is_called_sarathi_business_cloud(self):
		self.assertEqual(website("app_name"), "Sarathi Business Cloud")
		self.assertEqual(frappe.db.get_single_value("System Settings", "app_name"), "Sarathi Business Cloud")

	def test_no_screen_message_or_picture_shows_an_earlier_name(self):
		"""The module "Sarathi ERP Adapter" is an identifier that customer data depends on; it is not the product's name."""
		found = []
		for path in PUBLIC.parent.rglob("*"):
			if path.suffix not in (".py", ".js", ".css", ".svg", ".html") or "tests" in path.parts:
				continue
			for number, line in enumerate(path.read_text().splitlines(), 1):
				if re.search(r"Sarathi (AI )?ERP(?! adapter)", line, re.I):
					found.append(f"{path.name}:{number}")
		self.assertEqual(found, [])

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
		self.assertEqual(website("app_name"), "Sarathi Business Cloud")

	def test_branding_can_be_applied_before_the_setup_wizard_has_filled_in_the_mandatory_settings(self):
		"""`bench new-site --install-app` runs after_install on a site whose System Settings has no language or time zone yet."""
		from sarathi_erp_adapter import branding

		frappe.db.set_single_value("System Settings", {"language": "", "time_zone": "", "app_name": "Frappe"})
		branding.apply()
		self.assertEqual(frappe.db.get_single_value("System Settings", "app_name"), "Sarathi Business Cloud")
		self.assertFalse(frappe.db.get_single_value("System Settings", "language"))

	def test_the_desk_and_emails_load_the_brand_colours_after_frappes_own_styles(self):
		for hook in ("app_include_css", "email_css"):
			styles = frappe.get_hooks(hook)
			ours = [path for path in styles if path.startswith(f"/assets/{APP}/")]
			self.assertEqual(len(ours), 1, (hook, styles))
			self.assertGreater(
				styles.index(ours[0]), max(i for i, s in enumerate(styles) if s not in ours), hook
			)
			self.assertTrue((PUBLIC / ours[0].split(f"/assets/{APP}/", 1)[1]).is_file(), hook)

	def test_website_pages_get_the_brand_colours_unless_the_customer_has_their_own_theme(self):
		from sarathi_erp_adapter import branding

		for theme in (None, frappe._dict(), frappe._dict(name="Standard")):
			context = frappe._dict(theme=theme, web_include_css=["other.css"])
			self.assertEqual(branding.website_css(context), {"web_include_css": ["other.css", branding.CSS]})
			self.assertEqual(context.web_include_css, ["other.css"], "the shared hooks list must not change")
		own = frappe._dict(theme=frappe._dict(name="Customer Theme"), web_include_css=["other.css"])
		self.assertEqual(branding.website_css(own), {})

	def test_an_email_does_not_say_that_another_product_sent_it(self):
		"""Email clients show the footer under every email; the non-affiliation sentence has its place on the login page."""
		from frappe.email.email_body import get_footer

		self.assertNotIn("Sent via", get_footer(None))

	def test_two_step_sign_in_goes_by_the_products_name(self):
		"""It is in the email with the set-up link and in the authenticator app."""
		self.assertEqual(
			frappe.db.get_single_value("System Settings", "otp_issuer_name"), "Sarathi Business Cloud"
		)

	def test_an_email_button_is_brand_orange(self):
		from frappe.email.email_body import get_formatted_html

		html = get_formatted_html("Hello", '<a class="btn btn-primary" href="#">Open</a>')
		self.assertRegex(html.lower(), r'<a class="btn btn-primary"[^>]*background-color: ?#f87103')
