# SPDX-License-Identifier: GPL-3.0-only
"""What the admin site writes to people (story P9-13): the welcome email to a new client's account owner, and warnings to Sarathi's team.

The welcome email holds a link to set a password, never a password. The link is a key to the client's site, so it is kept nowhere: the
server's helper gives it through the environment (a command line is written to a log), and the email goes straight to the mail server
instead of through the Email Queue, whose list would show it.
"""

import json
import os
import re

import frappe
from frappe import _
from frappe.utils import cint, escape_html

from sarathi_erp_adapter import clients_admin

LINK = re.compile(r"https?://[a-z0-9.-]+(?::[0-9]+)?/update-password\?key=[A-Za-z0-9]{20,}")
GIVEN = "SARATHI_WELCOME_LINK"
HOURS = 24
WARNINGS = "sarathi_server_warnings"


def welcome(client: str, link: str, name: str, email: str) -> None:
	"""Raises when it was not sent."""
	clients_admin._admin_site_only()
	if not LINK.fullmatch(link):
		frappe.throw(_("The link to set a password is damaged."))
	text = [
		_("Hello {0},").format(escape_html(name)),
		_("Your Sarathi Business Cloud is ready."),
		f'<a class="btn btn-primary" href="{escape_html(link)}">{_("Choose your password")}</a>',
		_("This link works once, for {0} hours. If it no longer works, ask Sarathi for a new one.").format(
			HOURS
		),
		_("After that you sign in with this email address at {0}.").format(link.split("/update-password")[0]),
	]
	_send(email, _("Welcome to Sarathi Business Cloud"), "".join(f"<p>{line}</p>" for line in text))


def _send(email: str, subject: str, html: str) -> None:
	from frappe.email.doctype.email_account.email_account import EmailAccount
	from frappe.email.email_body import get_email

	if frappe.are_emails_muted():
		frappe.throw(_("Sending email is switched off on this site."))
	account = EmailAccount.find_default_outgoing()
	if not account:
		frappe.throw(_("The admin site has no email account for sending."))
	if account.get("service") == "Frappe Mail":
		frappe.throw(_("The welcome email needs an email account with a mail server (SMTP)."))
	message = get_email(
		[email],
		sender=account.default_sender,
		subject=subject,
		content=html,
		email_account=account,
		expose_recipients="header",  # else To holds a placeholder that only the Email Queue fills in
	)
	server = account.get_smtp_server()
	try:
		server.session.sendmail(account.email_id, [email], message.as_string())
	finally:
		server.quit()


def send_welcome(client: str, name: str, email: str) -> dict:
	"""For the server's helper. A failure is an answer, not an error: the client is ready all the same."""
	clients_admin._admin_site_only()
	link = os.environ.get(GIVEN, "")
	try:
		welcome(client, link, name, email)
	except Exception as exc:
		frappe.clear_messages()
		why = " ".join((str(exc) or type(exc).__name__).split())
		return {"sent": False, "why": (why.replace(link, "...") if link else why)[:200]}
	return {"sent": True, "why": ""}


# Warnings to the team
# --------------------


def _text(problem: dict) -> str:
	client, value = str(problem.get("client") or ""), cint(problem.get("value"))
	texts = {
		"disk": _("The server's disk is {0} percent full.").format(value),
		"backup": _("The last backup of {0} is {1} hours old.").format(client, value)
		if value
		else _("No backup of {0} was found.").format(client),
		"silent": _("{0} does not answer.").format(client),
	}
	return texts[problem["what"]]


def warn(problems: list) -> None:
	"""Everything that is wrong now. The screen shows it all; the team is written to only about what is new."""
	clients_admin._admin_site_only()
	known = {(p["what"], p.get("client") or "") for p in _saved()}
	frappe.db.set_default(WARNINGS, json.dumps(problems))
	new = [_text(p) for p in problems if (p["what"], p.get("client") or "") not in known]
	team = _team()
	if not new or not team:
		return
	for user in team:
		for text in new:
			frappe.get_doc(
				{
					"doctype": "Notification Log",
					"type": "Alert",
					"for_user": user,
					"subject": escape_html(text),
				}
			).insert(ignore_permissions=True)
	if clients_admin.mail_is_ready():
		frappe.sendmail(
			recipients=team,
			subject=_("Sarathi server: please look"),
			message="<br>".join(escape_html(text) for text in new),
		)


def _saved() -> list:
	return json.loads(frappe.db.get_default(WARNINGS) or "[]")


def warnings() -> list[str]:
	return [_text(p) for p in _saved()]


def _team() -> list[str]:
	having = frappe.get_all("Has Role", {"role": clients_admin.ROLE, "parenttype": "User"}, pluck="parent")
	return frappe.get_all("User", {"name": ("in", having or [""]), "enabled": 1}, pluck="name")
