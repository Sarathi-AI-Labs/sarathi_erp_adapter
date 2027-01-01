# SPDX-License-Identifier: GPL-3.0-only
"""The admin site's emails (story P9-13): the link is sent and kept nowhere, a failure is an answer, and the team hears of trouble once."""

import email
import os
from email import policy
from unittest.mock import MagicMock, patch

import frappe
from frappe.email.doctype.email_account.email_account import EmailAccount

from sarathi_erp_adapter import clients_admin as ca
from sarathi_erp_adapter import clients_mail as cm
from sarathi_erp_adapter.tests.test_clients_admin import OPERATOR, SITE, AdminSite, setting

KEY = "k3y" * 12
LINK = f"https://{SITE}/update-password?key={KEY}"
DISK = {"what": "disk", "client": "", "value": 83}
OLD = {"what": "backup", "client": SITE, "value": 14}
WHO = {"client": SITE, "name": "Asha <b>Rao", "email": "asha@example.com"}


class TestWelcome(AdminSite):
	def setUp(self):
		super().setUp()
		self.server = MagicMock()
		account = EmailAccount.from_record({"name": "Sarathi", "email_id": "hello@example.com"})
		account.get_smtp_server = lambda: self.server
		self.account = account
		for p in (
			patch.object(EmailAccount, "find_default_outgoing", side_effect=lambda: self.account),
			patch.object(frappe, "are_emails_muted", return_value=False),
			patch.dict(os.environ, {cm.GIVEN: LINK}),
		):
			p.start()
			self.addCleanup(p.stop)

	def sent(self) -> str:
		message = email.message_from_string(
			self.server.session.sendmail.call_args.args[2], policy=policy.default
		)
		return message.get_body(("html",)).get_content()

	def test_the_owner_gets_the_link(self):
		self.assertEqual(cm.send_welcome(**WHO), {"sent": True, "why": ""})
		args = self.server.session.sendmail.call_args.args
		self.assertEqual(args[:2], ("hello@example.com", ["asha@example.com"]))
		html = self.sent()
		self.assertIn(LINK, html)
		self.assertIn("24 hours", html)
		self.assertNotIn("<b>Rao", html)
		self.server.quit.assert_called_once()

	def test_the_email_is_addressed_to_the_owner(self):
		"""Frappe leaves a placeholder in To, which its own queue fills in; spam filters go by such a line."""
		cm.send_welcome(**WHO)
		message = email.message_from_string(
			self.server.session.sendmail.call_args.args[2], policy=policy.default
		)
		self.assertEqual(message["To"], "asha@example.com")
		self.assertNotIn("<!--", message.as_string().split("\n\n")[0])

	def test_the_link_is_kept_nowhere(self):
		before = (
			frappe.db.count("Email Queue"),
			frappe.db.count("Error Log"),
			frappe.db.count("Communication"),
		)
		cm.send_welcome(**WHO)
		self.server.session.sendmail.side_effect = OSError(f"refused {LINK}")
		answer = cm.send_welcome(**WHO)
		self.assertNotIn(KEY, frappe.as_json(answer))
		after = frappe.db.count("Email Queue"), frappe.db.count("Error Log"), frappe.db.count("Communication")
		self.assertEqual(before, after)

	def test_a_failure_is_an_answer(self):
		self.server.session.sendmail.side_effect = OSError("mailbox full")
		self.assertEqual(cm.send_welcome(**WHO), {"sent": False, "why": "mailbox full"})
		self.account = None
		self.assertIn("no email account", cm.send_welcome(**WHO)["why"])

	def test_only_a_link_to_set_a_password_is_sent(self):
		for bad in ("", f"https://{SITE}/app", "javascript:alert(1)", LINK + '"><script>', f"{LINK}&x=1"):
			with patch.dict(os.environ, {cm.GIVEN: bad}):
				self.assertFalse(cm.send_welcome(**WHO)["sent"])
		self.server.session.sendmail.assert_not_called()

	def test_other_sites_send_nothing(self):
		with setting(sarathi_admin_site=0), self.assertRaises(frappe.PermissionError):
			cm.send_welcome(**WHO)


class TestWarnings(AdminSite):
	def setUp(self):
		super().setUp()
		frappe.db.set_default(cm.WARNINGS, None)
		frappe.db.delete("Notification Log", {"for_user": OPERATOR})
		for p in (
			patch.object(ca, "mail_is_ready", return_value=True),
			patch.object(frappe, "sendmail"),
		):
			started = p.start()
			self.addCleanup(p.stop)
		self.mail = started

	def bells(self) -> list:
		return frappe.get_all("Notification Log", {"for_user": OPERATOR}, pluck="subject")

	def test_the_team_hears_of_each_trouble_once_and_the_screen_shows_it_while_it_lasts(self):
		cm.warn([DISK])
		cm.warn([{**DISK, "value": 84}, OLD])
		self.assertEqual(self.mail.call_count, 2)
		self.assertNotIn("disk", self.mail.call_args.kwargs["message"])
		self.assertIn(OPERATOR, self.mail.call_args.kwargs["recipients"])
		self.assertEqual(len(self.bells()), 2)
		self.assertEqual(
			ca.overview()["warnings"],
			["The server's disk is 84 percent full.", f"The last backup of {SITE} is 14 hours old."],
		)
		cm.warn([])
		self.assertEqual(ca.overview()["warnings"], [])
		self.assertEqual(self.mail.call_count, 2)
		cm.warn([OLD])  # it came back
		self.assertEqual(self.mail.call_count, 3)

	def test_a_site_that_is_silent_or_was_never_backed_up(self):
		cm.warn([{"what": "silent", "client": SITE, "value": 0}, {**OLD, "value": 0}])
		self.assertEqual(
			ca.overview()["warnings"], [f"{SITE} does not answer.", f"No backup of {SITE} was found."]
		)
