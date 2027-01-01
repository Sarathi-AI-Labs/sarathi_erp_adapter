# SPDX-License-Identifier: GPL-3.0-only
"""My Modules (story P8-06): the customer's Sarathi Account Owner asks for a module to be removed or added.

This site only records the request. A small helper on the server (sarathi-erp: scripts/helper.py) asks `due()` every minute, runs the
command and reports with `started()` and `finished()`; the site itself has no way to run anything on the server. A module that was
never added is not given to the helper: Sarathi adds it, and the request closes when the module is on.
"""

import frappe
from frappe import _
from frappe.utils import add_to_date, get_datetime, now_datetime
from frappe.website.page_renderers.template_page import TemplatePage

from sarathi_erp_adapter import modules_state

ROLE = "Sarathi Account Owner"
DOCTYPE = "Sarathi Module Request"
WAITING, ASKED, RUNNING, DONE, FAILED, CANCELLED, DECLINED = (
	"Waiting",
	"Asked Sarathi",
	"Running",
	"Done",
	"Failed",
	"Cancelled",
	"Declined",
)
OPEN = (WAITING, ASKED, RUNNING)
WARN_MINUTES = 5
ADDRESSES = {
	"crm": ("crm", "crm-form"),
	"helpdesk": ("helpdesk",),
	"hr_payroll": ("hrms", "hr"),
	"raven": ("raven",),
}


def not_on_a_shared_server() -> None:
	if modules_state.hosted():
		frappe.throw(
			_("On this server Sarathi changes the apps and installs the updates. Ask for an app in My Apps."),
			frappe.PermissionError,
		)


def _allowed() -> None:
	not_on_a_shared_server()
	if ROLE not in frappe.get_roles():
		frappe.throw(_("Only a Sarathi Account Owner may change the modules."), frappe.PermissionError)


@frappe.whitelist(methods=["GET"])
def overview() -> dict:
	_allowed()
	held = modules_state.overview()
	states = modules_state.states()
	modules = [
		{
			"key": key,
			"label": m.label,
			"state": states[key],
			"records": held[key]["records"],
			"action": "Remove" if states[key] == modules_state.ON else "Add",
			"needed_by": _needed_by(key, states),
			"seconds": _last_seconds("Remove" if states[key] == modules_state.ON else "Add"),
		}
		for key, m in modules_state.MODULES.items()
	]
	fields = ["name", "module", "action", "status", "run_at", "message"]
	rows = frappe.get_all(DOCTYPE, fields=fields, order_by="creation desc", limit=10)
	for row in rows:
		row["label"] = modules_state.MODULES[row["module"]].label
	return {
		"modules": modules,
		"open": next((r for r in rows if r["status"] in OPEN), None),
		"history": [r for r in rows if r["status"] not in OPEN][:5],
	}


def _needed_by(key: str, states: dict) -> str:
	needing = [k for k in modules_state.MODULES[key].needed_by if states[k] == modules_state.ON]
	return ", ".join(modules_state.MODULES[k].label for k in needing)


def _last_seconds(action: str) -> int | None:
	"""How long the site was closed the last time; None when it never happened here."""
	return frappe.db.get_value(
		DOCTYPE, {"action": action, "status": DONE, "seconds": (">", 0)}, "seconds", order_by="creation desc"
	)


@frappe.whitelist(methods=["POST"])
def request_change(module: str, action: str, run_at: str | None = None) -> dict:
	_allowed()
	if module not in modules_state.MODULES or action not in ("Remove", "Add"):
		frappe.throw(_("No such module or change."))
	frappe.db.get_value(
		"DocType", DOCTYPE, "name", for_update=True
	)  # two clicks at once: the second waits, then sees the first
	if frappe.db.exists(DOCTYPE, {"status": ("in", OPEN)}):
		frappe.throw(_("Another change is not finished yet. Wait for it or cancel it."))
	states, label = modules_state.states(), modules_state.MODULES[module].label
	if (action == "Add") == (states[module] == modules_state.ON) or (action, states[module]) == (
		"Remove",
		modules_state.NEVER,
	):
		frappe.throw(_("{0} is already {1}.").format(label, _(states[module])))
	if action == "Remove" and (plan := modules_state.plan_made_of(module)):
		frappe.throw(_("{0} cannot be removed: it is what the plan {1} is made of.").format(label, plan))
	if action == "Remove" and (blocker := _needed_by(module, states)):
		frappe.throw(_("{0} needs {1}. Remove {0} first.").format(blocker, label))
	when = get_datetime(run_at) if run_at else now_datetime()
	if when < add_to_date(now_datetime(), minutes=-1):
		frappe.throw(_("Choose a time in the future."))
	doc = frappe.get_doc(
		{
			"doctype": DOCTYPE,
			"module": module,
			"action": action,
			"run_at": when,
			"requested_by": frappe.session.user,
			"status": ASKED if states[module] == modules_state.NEVER else WAITING,
		}
	).insert(ignore_permissions=True)
	return {"name": doc.name, "status": doc.status}


@frappe.whitelist(methods=["POST"])
def cancel(name: str) -> dict:
	_allowed()
	if frappe.db.get_value(DOCTYPE, {"name": str(name)}, "status", for_update=True) not in (WAITING, ASKED):
		frappe.throw(_("Only a change that has not started can be cancelled."))
	frappe.db.set_value(DOCTYPE, name, "status", CANCELLED)
	return {"status": CANCELLED}


# For the server's helper (bench execute; not reachable over the web)
# --------------------------------------------------------------------


def close_added() -> None:
	"""A request to Sarathi is done when the module is on."""
	states = modules_state.states()
	for row in frappe.get_all(DOCTYPE, {"status": ASKED}, ["name", "module"]):
		if states[row.module] == modules_state.ON:
			finished(row.name, ok=True, message=_("Sarathi added it."), seconds=0)


def due() -> dict | None:
	"""The change to run now: an interrupted one first. Also warns people of a change that is near."""
	close_added()
	row = frappe.get_all(
		DOCTYPE,
		{"status": ("in", (WAITING, RUNNING))},
		["name", "action", "module", "status", "run_at", "warned"],
		limit=1,
	)
	if not row:
		return None
	row = row[0]
	if row.status == WAITING and get_datetime(row.run_at) > now_datetime():
		if not row.warned and get_datetime(row.run_at) <= add_to_date(now_datetime(), minutes=WARN_MINUTES):
			warn_people(get_datetime(row.run_at))
			frappe.db.set_value(DOCTYPE, row.name, "warned", 1)
		return None
	return {k: row[k] for k in ("name", "action", "module", "status")}


def warn_people(run_at) -> None:
	text = _(
		"From {0} nobody can save anything in Sarathi Business Cloud for a few minutes. Please save your work before."
	)
	frappe.publish_realtime("msgprint", text.format(run_at.strftime("%H:%M")), room="all")


def started(name: str) -> None:
	frappe.db.set_value(DOCTYPE, name, "status", RUNNING)


def finished(name: str, ok: bool, message: str = "", seconds: int = 0) -> None:
	"""Also right after a restore: the backup holds the request as Running."""
	doc = frappe.get_doc(DOCTYPE, name)
	doc.db_set({"status": DONE if ok else FAILED, "message": str(message)[:500], "seconds": int(seconds)})
	label = modules_state.MODULES[doc.module].label
	if ok:
		subject = (
			_("{0} is on").format(label)
			if doc.action == "Add"
			else _("{0} is removed; its records are kept").format(label)
		)
	else:
		subject = _("{0} could not be changed; everything is as it was").format(label)
	tell(doc, subject)


def tell(request, subject: str, text: str = "") -> None:
	"""The bell of the person who asked."""
	frappe.get_doc(
		{
			"doctype": "Notification Log",
			"type": "Alert",
			"for_user": request.requested_by,
			"subject": subject,
			"email_content": text,
			"document_type": DOCTYPE,
			"document_name": request.name,
		}
	).insert(ignore_permissions=True)


# The addresses of removed modules
# --------------------------------


def _module_at(path: str) -> str | None:
	first = (path or "").strip("/").split("/")[0]
	if modules_state.hosted():
		off = [key for key, state in modules_state.states().items() if state != modules_state.ON]
	else:
		off = modules_state.removed()
	return next((key for key in off if first in ADDRESSES.get(key, ())), None)


class SwitchedOffPage(TemplatePage):
	"""`page_renderer` hook: /crm and the like say that the module is switched off, instead of "not found"."""

	def __init__(self, path=None, http_status_code=None):
		self.off = _module_at(path)
		super().__init__(
			path="message" if self.off else path, http_status_code=404 if self.off else http_status_code
		)

	def can_render(self) -> bool:
		return bool(self.off)

	def render(self):
		context = {
			"indicator_color": "orange",
			"primary_action": "/desk",
			"primary_label": _("Go to the desk"),
		}
		if modules_state.hosted():  # without the name: anybody may type an address
			frappe.local.message_title = _("Not part of your subscription")
			frappe.local.message = _(
				"This app is not part of your subscription. Your Sarathi Account Owner can ask for it in My Apps."
			)
			context |= {"primary_action": "/desk/sarathi-apps", "primary_label": _("Back to my apps")}
		else:
			label = modules_state.MODULES[self.off].label
			frappe.local.message_title = _("{0} is switched off").format(label)
			frappe.local.message = _(
				"This module is switched off. Its records are kept. A Sarathi Account Owner can add it back in My Modules."
			)
		frappe.local.response["context"] = context
		self.set_standard_path("message")
		return super().render()


# The menu entry
# --------------


OWNER_ONLY = f'frappe.user.has_role("{ROLE}")'
MENU = (  # label, address, for whom
	("My Modules", "/desk/my-modules", f"!frappe.boot.sarathi_hosted && {OWNER_ONLY}"),
	(
		"My Teams",
		"/desk/my-teams",
		OWNER_ONLY,
	),  # also on a server with several clients: who is in a team is theirs to say
	("Updates", "/desk/sarathi-updates", f"!frappe.boot.sarathi_hosted && {OWNER_ONLY}"),
	(
		"My Apps",
		"/desk/sarathi-apps",
		"frappe.boot.sarathi_hosted",
	),  # in place of both, for everybody (P9-07)
)


def apply() -> bool:
	"""Our entries in the user menu. Idempotent; says whether it changed anything."""
	nav, changed = frappe.get_single("Navbar Settings"), False
	for label, route, condition in MENU:
		row = next((row for row in nav.settings_dropdown if row.route == route), None)
		if row is None:
			nav.append(
				"settings_dropdown",
				{
					"item_label": label,
					"item_type": "Route",
					"route": route,
					"condition": condition,
					"is_standard": 0,
				},
			)
		elif row.condition == OWNER_ONLY != condition:  # as it was before P9-07
			row.condition = condition
		else:
			continue
		changed = True
	if changed:
		nav.flags.ignore_permissions = True
		nav.save()
	return changed
