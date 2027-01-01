# SPDX-License-Identifier: GPL-3.0-only
"""The account owner gives staff their apps (story P9-09), on My Apps, on a server that hosts several clients.

Behind a tick is the role that the app itself has for ordinary staff, so nothing is kept beside Frappe's own permissions: a role that was
given in the user's settings shows as a tick, and a bigger role that opens the app too is named instead of being taken away unseen.
Finer permissions, and those of ERPNext itself, stay in the user's settings.
"""

import frappe
from frappe import _
from frappe.utils import cint

from sarathi_erp_adapter import client_apps, modules_state, my_teams, service_user

# App -> the roles that a tick gives. WhatsApp has none: only administrators set it up, and staff meet it inside the other apps.
ROLES: dict[str, tuple[str, ...]] = {
	"hr_payroll": ("HR User",),
	"whatsapp": (),
	"crm": ("Sales User",),
	"helpdesk": ("Agent",),
	"telephony": ("TP Agent",),
	"raven": ("Raven User",),
}
# Roles that open the app as well. They are not ours to take away with a tick.
OPENS_TOO: dict[str, tuple[str, ...]] = {
	"hr_payroll": ("HR Manager", "System Manager"),
	"whatsapp": ("System Manager",),
	"crm": ("Sales Manager", "System Manager"),
	"helpdesk": ("Agent Manager", "System Manager"),
	"telephony": ("TP Manager", "System Manager"),
	"raven": (),  # without its own role, Team Chat shuts the person's account there
}
NOT_PEOPLE = ("Administrator", "Guest")


def _only_the_owner() -> None:
	client_apps._only_here()
	if not client_apps._is_owner():
		frappe.throw(_("Only a Sarathi Account Owner may choose who uses which app."), frappe.PermissionError)


def _apps() -> list[str]:
	states = modules_state.states()
	return [key for key, roles in ROLES.items() if roles and states[key] == modules_state.ON]


def _state(user: str, key: str, roles: set[str]) -> dict:
	for role in OPENS_TOO[key]:
		if role in roles:
			return {"on": True, "because": role}
	on = roles.issuperset(ROLES[key])
	if on and key == "helpdesk":  # there, an agent who was switched off keeps the role
		on = frappe.db.get_value("HD Agent", {"user": user}, "is_active") != 0
	return {"on": on, "because": ""}


@frappe.whitelist(methods=["GET"])
def people() -> list[dict]:
	"""Everybody who works in this client's system, with the apps that a tick can give."""
	_only_the_owner()
	users = frappe.get_all(
		"User",
		{"enabled": 1, "user_type": "System User", "name": ["not in", NOT_PEOPLE]},
		["name", "full_name"],
		order_by="full_name, name",
	)
	roles: dict[str, set[str]] = {u.name: set() for u in users}
	for row in frappe.get_all(
		"Has Role", {"parenttype": "User", "parent": ["in", list(roles)]}, ["parent", "role"]
	):
		roles[row.parent].add(row.role)
	apps = _apps()
	return [
		{
			"user": u.name,
			"name": u.full_name or u.name,
			"apps": {key: _state(u.name, key, roles[u.name]) for key in apps},
		}
		for u in users
		if service_user.ROLE not in roles[u.name]
	]


@frappe.whitelist(methods=["POST"])
def set_app(user: str, key: str, on: int) -> dict:
	"""Give this person the app, or take it away. The answer is the person's row as it is then."""
	_only_the_owner()
	if key not in _apps():
		frappe.throw(_("This app cannot be given to staff here."))
	if user not in {p["user"] for p in people()}:
		frappe.throw(_("There is no such person among your staff."))
	label = _(modules_state.MODULES[key].label)
	doc = frappe.get_doc("User", user, for_update=True)
	was = _state(user, key, {r.role for r in doc.roles})
	if cint(on) and not was["on"]:
		doc.flags.ignore_permissions = True
		doc.add_roles(*ROLES[key])
	elif not cint(on) and was["because"]:
		frappe.throw(
			_(
				"{0} is open to this person because of the role {1}. Change that in the user's settings."
			).format(label, _(was["because"]))
		)
	elif not cint(on) and was["on"] and (given := my_teams.teams_that_give(user, ROLES[key])):
		frappe.throw(
			_("{0} comes with this person's team {1}. Change that in My Teams.").format(
				label, ", ".join(_(name) for name in given)
			)
		)
	elif not cint(on) and was["on"]:
		doc.flags.ignore_permissions = True
		doc.remove_roles(*ROLES[key])
	if key == "helpdesk" and not was["because"]:
		_agent(doc, cint(on))
	row = next(p for p in people() if p["user"] == user)
	if row["apps"][key]["on"] != bool(
		cint(on)
	):  # a role profile puts its own roles back when the user is saved
		profiles = ", ".join(p.role_profile for p in doc.get("role_profiles") or [])
		frappe.throw(
			_(
				"The role profile {0} decides what this person may use. Change it in the user's settings."
			).format(profiles)
		)
	return row


def _agent(user, on: int) -> None:
	"""Customer Support gives tickets only to people on its own list of agents."""
	name = frappe.db.get_value("HD Agent", {"user": user.name})
	if name:
		agent = frappe.get_doc("HD Agent", name)
		if agent.is_active != on:
			agent.is_active = on
			agent.save(ignore_permissions=True)
	elif on:
		frappe.get_doc(
			{"doctype": "HD Agent", "user": user.name, "agent_name": user.full_name, "is_active": 1}
		).insert(ignore_permissions=True)
