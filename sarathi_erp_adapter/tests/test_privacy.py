# SPDX-License-Identifier: GPL-3.0-only
"""Privacy notice and grievance contact on the login page and in the About dialog (story P7-05, architecture section 8.5).
Run: bench --site <site> run-tests --app sarathi_erp_adapter"""

import frappe
from frappe.tests import IntegrationTestCase

URL_FIELD = "sarathi_privacy_notice_url"
CONTACT_FIELD = "sarathi_grievance_contact"


def set_settings(url="", contact=""):
	frappe.db.set_single_value("Website Settings", URL_FIELD, url)
	frappe.db.set_single_value("Website Settings", CONTACT_FIELD, contact)


class TestPrivacyFields(IntegrationTestCase):
	def test_the_two_fields_exist_on_website_settings_after_install(self):
		from sarathi_erp_adapter import privacy

		privacy.apply()
		meta = frappe.get_meta("Website Settings")
		self.assertTrue(meta.has_field(URL_FIELD) and meta.has_field(CONTACT_FIELD))
		self.assertEqual(meta.get_field(URL_FIELD).options, "URL")

	def test_applying_twice_changes_nothing(self):
		from sarathi_erp_adapter import privacy

		privacy.apply()
		before = frappe.db.get_all(
			"Custom Field",
			filters={"dt": "Website Settings", "fieldname": ["like", "sarathi_%"]},
			fields=["name", "modified"],
			order_by="name",
		)
		privacy.apply()
		after = frappe.db.get_all(
			"Custom Field",
			filters={"dt": "Website Settings", "fieldname": ["like", "sarathi_%"]},
			fields=["name", "modified"],
			order_by="name",
		)
		self.assertEqual(before, after)
		self.assertEqual(len(before), 3)


class TestPrivacyLinks(IntegrationTestCase):
	def setUp(self):
		from sarathi_erp_adapter import privacy

		privacy.apply()
		self.addCleanup(set_settings)

	def test_nothing_shows_when_both_are_empty(self):
		from sarathi_erp_adapter import notices, privacy

		set_settings()
		self.assertEqual(
			privacy.get(), {"privacy_notice_url": "", "grievance_contact": "", "grievance_url": ""}
		)
		html = notices.footer_links_html()
		self.assertNotIn("Privacy notice", html)
		self.assertNotIn("Grievance", html)

	def test_the_notice_link_shows_when_set(self):
		from sarathi_erp_adapter import notices

		set_settings(url="https://example.test/privacy")
		html = notices.footer_links_html()
		self.assertIn('<a href="https://example.test/privacy"', html)
		self.assertIn("Privacy notice", html)
		self.assertNotIn("Grievance", html)
		self.assertEqual(notices.links()["privacy_notice_url"], "https://example.test/privacy")

	def test_an_email_grievance_contact_is_a_mailto_link_and_a_name_is_plain_text(self):
		from sarathi_erp_adapter import notices, privacy

		set_settings(contact="Asha Rao, grievance@example.test")
		got = privacy.get()
		self.assertEqual(got["grievance_url"], "mailto:grievance@example.test")
		self.assertIn('href="mailto:grievance@example.test"', notices.footer_links_html())
		set_settings(contact="Asha Rao, Pune office")
		self.assertEqual(privacy.get()["grievance_url"], "")
		html = notices.footer_links_html()
		self.assertIn("Grievance contact: Asha Rao, Pune office", html)
		self.assertNotIn("mailto:", html)

	def test_both_show_together_and_reach_the_about_dialog_boot(self):
		from sarathi_erp_adapter import notices

		set_settings(url="https://example.test/privacy", contact="grievance@example.test")
		boot = frappe._dict()
		notices.boot_session(boot)
		self.assertEqual(boot.sarathi_links["privacy_notice_url"], "https://example.test/privacy")
		self.assertEqual(boot.sarathi_links["grievance_contact"], "grievance@example.test")
		set_settings()
		notices.boot_session(boot)
		self.assertEqual(boot.sarathi_links["privacy_notice_url"], "")
		self.assertEqual(boot.sarathi_links["grievance_contact"], "")

	def test_an_unsafe_address_is_never_made_a_link(self):
		from sarathi_erp_adapter import notices, privacy

		for bad in (
			"javascript:alert(1)",
			"data:text/html,x",
			"//evil.test/x",
			"ftp://example.test/x",
			"not a url",
			" ",
		):
			set_settings(url=bad)
			self.assertEqual(privacy.get()["privacy_notice_url"], "", bad)
			self.assertNotIn("Privacy notice", notices.footer_links_html(), bad)

	def test_markup_in_the_values_is_escaped(self):
		from sarathi_erp_adapter import notices

		set_settings(url='https://example.test/a"><script>x</script>', contact="<img src=x onerror=alert(1)>")
		html = notices.footer_links_html()
		self.assertNotIn("<script>", html)
		self.assertNotIn("<img", html)

	def test_the_website_footer_context_carries_the_links(self):
		from sarathi_erp_adapter import notices

		set_settings(url="https://example.test/privacy")
		out = notices.update_website_context({"footer_powered": "Sarathi Business Cloud"})
		self.assertIn("Privacy notice", out["footer_powered"])
		self.assertTrue(out["footer_powered"].startswith("Sarathi Business Cloud"))
