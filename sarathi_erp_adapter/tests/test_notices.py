# SPDX-License-Identifier: GPL-3.0-only
"""Source code and Open-source notices links (story P1-12, architecture section 8.3).
Run: bench --site <site> run-tests --app sarathi_erp_adapter"""

import os
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

APP = "sarathi_erp_adapter"
REPO = "https://github.com/Sarathi-AI-Labs/sarathi_erp_adapter"


def with_release(value):
	env = {k: v for k, v in os.environ.items() if k != "SARATHI_RELEASE"}
	if value is not None:
		env["SARATHI_RELEASE"] = value
	return mock.patch.dict(os.environ, env, clear=True)


class TestRelease(IntegrationTestCase):
	def test_the_release_comes_from_the_image_environment(self):
		from sarathi_erp_adapter import notices

		with with_release("v2026.12.0"):
			self.assertEqual(notices.release(), "v2026.12.0")

	def test_without_a_release_the_site_says_it_is_a_development_build(self):
		from sarathi_erp_adapter import notices

		for value in (None, "", "   "):
			with with_release(value):
				self.assertEqual(notices.release(), "development")

	def test_a_malformed_release_is_never_put_into_a_link(self):
		from sarathi_erp_adapter import notices

		for value in ('v1"><script>alert(1)</script>', "v1/../../x", "v 1", "x" * 80):
			with with_release(value):
				self.assertEqual(notices.release(), "development", value)


RELEASE_KEYS = ("release", "source_url", "notices_url")


def release_links(links: dict) -> dict:
	"""The release part of notices.links(); the privacy notice and grievance contact (story P7-05) are tested in test_privacy."""
	return {key: links[key] for key in RELEASE_KEYS}


class TestLinks(IntegrationTestCase):
	def test_a_release_links_to_its_public_release_page_and_its_notices_file(self):
		from sarathi_erp_adapter import notices

		with with_release("v2026.12.0"):
			self.assertEqual(
				release_links(notices.links()),
				{
					"release": "v2026.12.0",
					"source_url": f"{REPO}/releases/tag/v2026.12.0",
					"notices_url": f"{REPO}/releases/download/v2026.12.0/THIRD-PARTY-NOTICES.md",
				},
			)

	def test_a_development_build_links_to_the_source_branch_and_the_releases_list(self):
		from sarathi_erp_adapter import notices

		with with_release(None):
			self.assertEqual(
				release_links(notices.links()),
				{
					"release": "development",
					"source_url": f"{REPO}/tree/develop",
					"notices_url": f"{REPO}/releases",
				},
			)

	def test_anyone_can_read_the_links_without_logging_in(self):
		from sarathi_erp_adapter import notices

		self.assertIn(notices.get_links, frappe.guest_methods)
		with with_release("v2026.12.0"):
			self.assertEqual(notices.get_links(), notices.links())


class TestWhereTheLinksAppear(IntegrationTestCase):
	def test_the_hooks_are_registered(self):
		self.assertIn(f"{APP}.notices.boot_session", frappe.get_hooks("boot_session", app_name=APP))
		self.assertIn(
			f"{APP}.notices.update_website_context", frappe.get_hooks("update_website_context", app_name=APP)
		)

	def test_the_desk_boot_carries_the_links_for_the_about_dialog(self):
		from sarathi_erp_adapter import notices

		bootinfo = frappe._dict()
		with with_release("v2026.12.0"):
			notices.boot_session(bootinfo)
			expected = notices.links()
		self.assertEqual(bootinfo.sarathi_links, expected)
		self.assertEqual(expected["release"], "v2026.12.0")

	def test_the_website_footer_keeps_the_branding_and_adds_both_links_with_the_release(self):
		from sarathi_erp_adapter import branding, notices

		with with_release("v2026.12.0"):
			values = notices.update_website_context(frappe._dict(footer_powered=branding.FOOTER))
		footer = values["footer_powered"]
		self.assertIn(branding.FOOTER, footer)
		self.assertIn(f'<a href="{REPO}/releases/tag/v2026.12.0"', footer)
		self.assertIn(">Source code</a>", footer)
		self.assertIn(f'<a href="{REPO}/releases/download/v2026.12.0/THIRD-PARTY-NOTICES.md"', footer)
		self.assertIn(">Open-source notices</a>", footer)
		self.assertIn("Release v2026.12.0", footer)

	def test_the_footer_links_appear_even_when_the_footer_text_was_cleared(self):
		from sarathi_erp_adapter import notices

		values = notices.update_website_context(frappe._dict())
		self.assertIn(">Source code</a>", values["footer_powered"])
