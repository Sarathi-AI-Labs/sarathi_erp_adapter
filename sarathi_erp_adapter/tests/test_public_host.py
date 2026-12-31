# SPDX-License-Identifier: GPL-3.0-only
"""Frappe sees the public address of a site whose name on the server is another one (story P9-19).
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_public_host"""

from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase
from frappe.utils.data import get_request_host
from frappe.www.login import sanitize_redirect
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from sarathi_erp_adapter import public_host

PUBLIC = "erp.acme.in"


class TestPublicHost(UnitTestCase):
	def request(self, host: str, host_name: str | None, came_by: str = "https") -> str:
		"""What Frappe takes the host of this request for, after the hook. The last step inside the server is always plain http."""
		headers = {"X-Forwarded-Proto": came_by}
		request = Request(
			EnvironBuilder(path="/login", base_url=f"http://{host}", headers=headers).get_environ()
		)
		conf = frappe._dict({**frappe.local.conf, "host_name": host_name})
		if hasattr(frappe.local, "request"):
			self.addCleanup(setattr, frappe.local, "request", frappe.local.request)
		else:  # Frappe asks whether there is one, so none must stay none for the tests after this one
			self.addCleanup(delattr, frappe.local, "request")
		frappe.local.request = request
		with patch.object(frappe.local, "conf", conf):
			public_host.use_public_host()
		return get_request_host(frappe.local.request)

	def test_the_name_on_the_server_becomes_the_public_address(self):
		self.assertEqual(self.request(frappe.local.site, f"https://{PUBLIC}"), PUBLIC)
		self.assertEqual(
			sanitize_redirect(f"https://{PUBLIC}/desk/user"), f"https://{PUBLIC}/desk/user"
		)  # sign-in goes on to the page that was asked for

	def test_a_visit_by_plain_http_stays_one(self):
		self.request(frappe.local.site, f"https://{PUBLIC}", came_by="http")
		self.assertEqual(
			frappe.local.request.scheme, "http"
		)  # or a login cookie would be marked for https only

	def test_another_site_is_still_no_place_to_go_on_to(self):
		self.request(frappe.local.site, f"https://{PUBLIC}")
		self.assertEqual(sanitize_redirect("https://evil.example/x"), f"https://{PUBLIC}/desk")

	def test_an_address_with_a_port_or_without_a_scheme(self):
		self.assertEqual(self.request(frappe.local.site, "http://203.0.113.7:8080"), "203.0.113.7:8080")
		self.assertEqual(self.request(frappe.local.site, PUBLIC), PUBLIC)

	def test_nothing_changes_without_an_address_or_for_another_host(self):
		self.assertEqual(self.request(frappe.local.site, None), frappe.local.site)
		self.assertEqual(self.request("other.example", f"https://{PUBLIC}"), "other.example")

	def test_it_runs_before_every_request(self):
		self.assertEqual(
			frappe.get_hooks("before_request", app_name="sarathi_erp_adapter")[0],
			"sarathi_erp_adapter.public_host.use_public_host",
		)
