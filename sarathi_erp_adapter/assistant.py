# SPDX-License-Identifier: GPL-3.0-only
"""The Sarathi Assistant page's server side (story P5-08, architecture sections 5.3 and 7.1).

The page asks a question; this module sends it to Core with a token for the LOGGED-IN user, issued exactly as `core_auth.issue_token`
does (only the capabilities that user's roles and User Permissions allow). Core then asks this adapter for the records as that same
user (`core_auth.fetch_records`), so Frappe's own permissions decide what the answer can mention. Nothing about who is asking comes
from the request: the user is the session's, the tenant is the site's. Errors shown to the user never carry Core's address, a token or
Core's own messages.
"""

import frappe
import requests
from frappe import _

from sarathi_erp_adapter import capabilities, core_auth

TIMEOUT_SECONDS = 25
MAX_QUESTION = 500
ANSWER_FIELDS = ("answer", "count", "truncated", "doctype", "records")


@frappe.whitelist(methods=["POST"])
def ask(question) -> dict:
	user = frappe.session.user
	if user == "Guest":
		frappe.throw(_("Log in first."), frappe.PermissionError)
	if not isinstance(question, str) or not question.strip() or len(question) > MAX_QUESTION:
		frappe.throw(_("Ask a question of 1 to {0} characters.").format(MAX_QUESTION), frappe.ValidationError)
	settings = frappe.get_single(core_auth.SETTINGS)
	if not settings.core_url:
		frappe.throw(_("Sarathi Core is not connected on this site."), frappe.ValidationError)
	caps = capabilities.derive(frappe.get_roles(user), core_auth._restricted(user))
	if "agents:read" not in caps:
		frappe.throw(_("You may not use the Sarathi Assistant."), frappe.PermissionError)
	token = core_auth._sign(user, caps)
	try:
		reply = requests.post(
			f"{settings.core_url.rstrip('/')}/agents/assistant/ask",
			json={"question": question.strip()},
			headers={"Authorization": f"Bearer {token}"},
			timeout=TIMEOUT_SECONDS,
		)
	except requests.RequestException:
		frappe.throw(
			_("The Sarathi Assistant could not be reached. Try again in a moment."), frappe.ValidationError
		)
	if reply.status_code != 200:
		frappe.throw(
			_("The Sarathi Assistant could not answer ({0}).").format(reply.status_code),
			frappe.ValidationError,
		)
	body = reply.json()
	if not isinstance(body, dict):
		frappe.throw(_("The Sarathi Assistant sent an answer this page cannot read."), frappe.ValidationError)
	return {key: body.get(key) for key in ANSWER_FIELDS}
