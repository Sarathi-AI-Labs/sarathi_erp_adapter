# SPDX-License-Identifier: GPL-3.0-only
"""On a site that Sarathi hosts, the account Administrator is Sarathi's alone (story P9-28).

Frappe asks no permission of Administrator, so the client's plan and a suspension do not hold for it. The client's own administrators are
System Managers: they run their site, but nothing they set up may act as Administrator. Hence, on such a site:

- Administrator signs in with its password only, never with a key or a token;
- its user record is changed only by Administrator itself or by a command on the server, not by a notification or another rule;
- an automation acts as the person who wrote it, and an AI trigger as somebody other than Administrator;
- what the scheduler calls comes from the apps, and packages, which write records without asking permission, are not imported.

A customer's own server is left alone: there, Administrator is the customer's.
"""

import frappe
from frappe import _

from sarathi_erp_adapter.modules_state import hosted

ADMIN = "Administrator"
CALLS = ("method", "server_script", "scheduler_event")  # the fields of a scheduled job that say what runs


def by_sarathi(doc=None) -> bool:
	"""Whether Sarathi itself does this: an update, a command on the server, or Administrator in the browser. A background job does not
	count, because whatever a client set up runs there as Administrator too."""
	if any(frappe.flags.get(flag) for flag in ("in_install", "in_migrate", "in_patch", "in_uninstall")):
		return True
	if doc and doc.get("flags") and doc.flags.in_notification_update:
		return False
	if getattr(frappe.local, "job", None):
		return False
	return frappe.session.user == ADMIN or not getattr(frappe.local, "request", None)


def _refuse(message: str) -> None:
	frappe.throw(message, frappe.PermissionError)


def refuse_sign_in() -> None:
	"""auth_hooks: runs on every request, after Frappe has settled who it is from."""
	if frappe.session.user == ADMIN and frappe.get_request_header("Authorization") and hosted():
		raise frappe.AuthenticationError


def check_user(doc, method=None) -> None:
	if doc.name == ADMIN and hosted() and not by_sarathi(doc):
		_refuse(_("This account belongs to Sarathi and cannot be changed here."))


def check_job(doc, method=None) -> None:
	if hosted() and not by_sarathi(doc) and any(doc.has_value_changed(field) for field in CALLS):
		_refuse(
			_("Scheduled jobs come with the apps. You can stop one, but not add one or change what it does.")
		)


def check_package(doc, method=None) -> None:
	if hosted() and not by_sarathi(doc):
		_refuse(_("Packages cannot be imported here. Please contact Sarathi."))


def check_trigger(doc, method=None) -> None:
	if doc.enabled and (doc.run_as or doc.owner) == ADMIN and hosted() and not by_sarathi(doc):
		_refuse(_("Choose a person under Run As. Administrator belongs to Sarathi."))


def set_automation_user(doc, method=None) -> None:
	"""Frappe fills in Administrator when nobody is chosen. Show the person whom `guard` lets it run as."""
	if doc.run_as == "Automation User" and doc.automation_user == ADMIN and hosted() and not by_sarathi(doc):
		doc.automation_user = _author(doc)


def _author(rule) -> str:
	"""The client's person who wrote the rule or changed it last; Administrator when none of them touched it."""
	return next((user for user in (rule.modified_by, rule.owner) if user and user != ADMIN), ADMIN)


def guard(**_kwargs) -> None:
	"""before_request and before_job hook: an automation that would run as Administrator runs as its author. Who set it off, or who owns
	the record, can be Administrator without anybody choosing that, so it is decided when it runs."""
	from frappe.automation_engine import runner

	original = runner._execution_user
	if getattr(original, "sarathi_guard", False):
		return

	def _execution_user(rule, row, doc):
		user = original(rule, row, doc)
		return _author(rule) if user == ADMIN and hosted() else user

	_execution_user.sarathi_guard = True
	runner._execution_user = _execution_user
