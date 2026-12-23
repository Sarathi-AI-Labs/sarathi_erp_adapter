# SPDX-License-Identifier: GPL-3.0-only
"""Story P5-08 on a bench: the Sarathi Assistant page asks Core AS THE LOGGED-IN USER. Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_assistant"""

import json
from unittest import mock

import frappe
import requests
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import assistant, capabilities, core_auth, core_tokens
from sarathi_erp_adapter.tests.test_core_auth import make_user, pair, purge_fixtures


class Reply:
	def __init__(self, status=200, body=None):
		self.status_code, self._body = (
			status,
			body
			if body is not None
			else {"answer": "You can see no Item records.", "count": 0, "records": [], "doctype": "Item"},
		)

	def json(self):
		return self._body


def claims_of(token: str) -> dict:
	import base64

	part = token.split(".")[1]
	return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


class TestAssistant(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(purge_fixtures, frappe.utils.now_datetime())

	def setUp(self):
		self.priv, _ = pair()
		core_auth.set_keys("adapter-t-1", self.priv, "core-t-1", pair()[1], "http://core.invalid:8080/")
		self.addCleanup(frappe.set_user, "Administrator")
		self.asha = make_user("p508.asha@example.com", ["Stock User"])

	def test_every_desk_user_may_ask_and_nobody_else_gets_the_capability_by_that_route(self):
		self.assertIn("agents:read", capabilities.derive(["Desk User"], restricted=False))
		self.assertIn(
			"agents:read", capabilities.derive(["Desk User"], restricted=True)
		)  # restriction removes only the tenant-wide capability
		self.assertNotIn("agents:read", capabilities.derive(["Guest"], restricted=False))
		self.assertNotIn(capabilities.TENANT_WIDE, capabilities.derive(["Desk User"], restricted=False))

	def test_the_question_goes_to_core_with_a_token_naming_the_logged_in_user_only(self):
		frappe.set_user(self.asha)
		with mock.patch.object(assistant.requests, "post", return_value=Reply()) as post:
			out = assistant.ask("How many items can I see?")
		self.assertEqual(out["count"], 0)
		(url,), kw = post.call_args
		self.assertEqual(url, "http://core.invalid:8080/agents/assistant/ask")
		self.assertEqual(
			kw["json"], {"question": "How many items can I see?"}
		)  # no user, no tenant, nothing else in the body
		claims = claims_of(kw["headers"]["Authorization"].removeprefix("Bearer "))
		self.assertEqual(
			(claims["user"], claims["tenant"], claims["aud"]), (self.asha, frappe.local.site, "sarathi-core")
		)
		self.assertIn("agents:read", claims["capabilities"])
		self.assertNotIn(capabilities.TENANT_WIDE, claims["capabilities"])

	def test_a_user_with_company_permissions_asks_with_a_restricted_token(self):
		other = "P508 Co"
		if not frappe.db.exists("Company", other):
			frappe.get_doc(
				{
					"doctype": "Company",
					"company_name": other,
					"abbr": "P508",
					"default_currency": "INR",
					"country": "India",
				}
			).insert(ignore_permissions=True)
		mgr = make_user("p508.mgr@example.com", ["Stock Manager"])
		frappe.db.delete("User Permission", {"user": mgr})
		frappe.get_doc(
			{"doctype": "User Permission", "user": mgr, "allow": "Company", "for_value": other}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.db.delete, "User Permission", {"user": mgr})
		frappe.set_user(mgr)
		with mock.patch.object(assistant.requests, "post", return_value=Reply()) as post:
			assistant.ask("list items")
		self.assertNotIn(
			capabilities.TENANT_WIDE,
			claims_of(post.call_args.kwargs["headers"]["Authorization"].removeprefix("Bearer "))[
				"capabilities"
			],
		)

	def test_a_guest_cannot_ask_and_nothing_is_sent(self):
		frappe.set_user("Guest")
		with mock.patch.object(assistant.requests, "post") as post, self.assertRaises(frappe.PermissionError):
			assistant.ask("list items")
		post.assert_not_called()

	def test_a_site_not_connected_to_core_says_so_and_sends_nothing(self):
		frappe.set_user(self.asha)
		frappe.db.set_single_value(core_auth.SETTINGS, "core_url", "")
		with mock.patch.object(assistant.requests, "post") as post, self.assertRaises(frappe.ValidationError):
			assistant.ask("list items")
		post.assert_not_called()

	def test_bad_questions_are_refused_before_any_call(self):
		frappe.set_user(self.asha)
		with mock.patch.object(assistant.requests, "post") as post:
			for bad in ("", "   ", "x" * 501, None, 5, ["a"]):
				with self.assertRaises(frappe.ValidationError):
					assistant.ask(bad)
		post.assert_not_called()

	def test_core_failures_are_plain_messages_that_leak_nothing(self):
		frappe.set_user(self.asha)
		for effect in (
			requests.ConnectionError("http://core.invalid secret-host"),
			requests.Timeout("slow"),
			Reply(502, {"detail": "the ERP could not be asked"}),
			Reply(503, {"detail": "x"}),
			Reply(403, {"detail": "forbidden"}),
			Reply(200, ["not", "an", "object"]),
		):
			kw = {"side_effect": effect} if isinstance(effect, Exception) else {"return_value": effect}
			with (
				mock.patch.object(assistant.requests, "post", **kw),
				self.assertRaises(frappe.ValidationError) as e,
			):
				assistant.ask("list items")
			self.assertNotIn("secret-host", str(e.exception))
			self.assertNotIn("core.invalid", str(e.exception))

	def test_only_the_expected_fields_of_the_answer_reach_the_browser(self):
		frappe.set_user(self.asha)
		body = {
			"answer": "You can see 1 Item record: I-1.",
			"count": 1,
			"truncated": False,
			"doctype": "Item",
			"records": [{"name": "I-1"}],
			"internal": "never",
			"token": "never",
		}
		with mock.patch.object(assistant.requests, "post", return_value=Reply(200, body)):
			out = assistant.ask("list items")
		self.assertEqual(set(out), {"answer", "count", "truncated", "doctype", "records"})

	def test_the_method_is_whitelisted_for_logged_in_users_only(self):
		self.assertIn(assistant.ask, frappe.whitelisted)
		self.assertNotIn(assistant.ask, frappe.guest_methods)

	def test_the_desk_page_exists_for_desk_users_only(self):
		self.assertTrue(frappe.db.exists("Page", "sarathi-assistant"))
		roles = {r.role for r in frappe.get_doc("Page", "sarathi-assistant").roles}
		self.assertEqual(roles, {"Desk User"})
