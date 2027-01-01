# SPDX-License-Identifier: GPL-3.0-only
"""My Teams (story P10-04): the customer's account owner gives each person their teams.

One "Sarathi Team Member" record for each person holds the choice and what we gave for it: roles, limits and the first page. Only
what we gave is ever taken away, so access given by hand stays.
"""

import json

import frappe
from frappe import _

from sarathi_erp_adapter import teams
from sarathi_erp_adapter.my_modules import ROLE

DOCTYPE = "Sarathi Team Member"
LIMITS = ("Company", "Branch", "Warehouse")
NOT_PEOPLE = ("Administrator", "Guest")
SERVICE = "Sarathi Automation"
CARETAKERS = {"System Manager", "Sarathi Support"}


def _allowed() -> None:
	if ROLE not in frappe.get_roles():
		frappe.throw(_("Only a Sarathi Account Owner may change the teams."), frappe.PermissionError)


def page_of(key: str) -> str | None:
	"""The team's page, once it exists (P10-05)."""
	name = f"Sarathi {teams.TEAMS[key].label}"
	return name if frappe.db.exists("Workspace", name) else None


def _roles_of(user: str) -> list[str]:
	return frappe.get_all("Has Role", {"parent": user, "parenttype": "User"}, pluck="role")


def _services() -> set[str]:
	return set(frappe.get_all("Has Role", {"role": SERVICE, "parenttype": "User"}, pluck="parent"))


def _is_staff(user_type: str, roles) -> bool:
	"""Someone with desk access, or a new login without any access yet. A customer's portal login has a role and is not staff."""
	return user_type == "System User" or not roles


def _member(user: str):
	"""The person's record, locked: two clicks at once must not both start from the old state."""
	row = frappe.db.get_value(
		"User", {"name": str(user)}, ["enabled", "user_type"], as_dict=True, for_update=True
	)
	known = row and frappe.db.exists(DOCTYPE, user)
	if (
		not row
		or not row.enabled
		or user in NOT_PEOPLE
		or user in _services()
		or not (known or _is_staff(row.user_type, _roles_of(user)))
	):
		frappe.throw(_("Choose an active person of your company."))
	if known:
		return frappe.get_doc(DOCTYPE, user, for_update=True)
	return frappe.get_doc(
		{"doctype": DOCTYPE, "user": user, "teams": "{}", "roles_given": "[]", "limits_given": "[]"}
	)


def _save(member) -> None:
	member.flags.ignore_permissions = True
	member.save()


def _sync(member) -> None:
	"""Give the roles and the first page that the choice asks for, and take away only what we gave."""
	chosen = json.loads(member.teams)
	wanted = {role for key, level in chosen.items() for role in teams.roles_for(key, level)}
	if member.payroll:
		wanted.add(teams.PAYROLL)
	user = frappe.get_doc("User", member.user)
	if user.role_profiles:
		frappe.throw(
			_("The access of {0} comes from a role profile. Take the role profile away first.").format(
				user.name
			)
		)
	has, given = {row.role for row in user.roles}, set(json.loads(member.roles_given))
	add, remove = wanted - has, (given - wanted) & has

	first = next((page for key in teams.TEAMS if key in chosen and (page := page_of(key))), None)
	theirs = user.default_workspace and user.default_workspace != member.page_given
	page = user.default_workspace if theirs else first

	if add or remove or page != user.default_workspace:
		user.append_roles(*sorted(add))
		user.set("roles", [row for row in user.roles if row.role not in remove])
		user.default_workspace = page
		user.flags.ignore_permissions = True
		user.save()
	member.roles_given = json.dumps(sorted((given & wanted) | add))
	member.page_given = None if theirs else first
	_save(member)


def teams_that_give(user: str, roles) -> list[str]:
	"""The names of this person's teams that one of these roles comes with: taken away elsewhere, it would come back with the next update."""
	chosen = json.loads(frappe.db.get_value(DOCTYPE, user, "teams") or "{}")
	return [
		teams.TEAMS[key].label for key, level in chosen.items() if {*teams.roles_for(key, level)} & {*roles}
	]


@frappe.whitelist(methods=["GET"])
def people() -> dict:
	_allowed()
	members = {row.user: row for row in frappe.get_all(DOCTYPE, fields=["*"], limit=0)}
	skip = {*NOT_PEOPLE, *_services()}
	users = frappe.get_all(
		"User",
		filters={"enabled": 1},
		fields=["name", "full_name", "user_type"],
		order_by="full_name, name",
		limit=0,
	)
	roles: dict[str, set[str]] = {}
	for row in frappe.get_all("Has Role", {"parenttype": "User"}, ["parent", "role"], limit=0):
		roles.setdefault(row.parent, set()).add(row.role)
	limits: dict[str, dict] = {}
	for row in frappe.get_all(
		"User Permission",
		{"allow": ("in", LIMITS), "apply_to_all_doctypes": 1},
		["user", "allow", "for_value"],
		limit=0,
	):
		limits.setdefault(row.user, {}).setdefault(row.allow, []).append(row.for_value)
	shown = []
	for user in users:
		member = members.get(user.name)
		if user.name in skip or not (member or _is_staff(user.user_type, roles.get(user.name))):
			continue
		given = set(json.loads(member.roles_given)) if member else set()
		shown.append(
			{
				"user": user.name,
				"full_name": user.full_name,
				"teams": json.loads(member.teams) if member else {},
				"payroll": bool(member and member.payroll),
				"limits": limits.get(user.name, {}),
				"other_roles": sorted(roles.get(user.name, set()) - given),
			}
		)
	return {
		"people": shown,
		"teams": [
			{"key": key, "label": teams.TEAMS[key].label, "work": bool(teams.TEAMS[key].work_roles)}
			for key in teams.available()
		],
		"payroll": "hr" in teams.available(),
		"limits": [d for d in LIMITS if frappe.db.exists("DocType", d)],
	}


@frappe.whitelist(methods=["POST"])
def set_team(user: str, team: str, level: str | None = None) -> dict:
	_allowed()
	level = level or None
	if (
		team not in teams.available()
		or level not in (None, teams.VIEW, teams.WORK)
		or (level == teams.WORK and not teams.TEAMS[team].work_roles)
	):
		frappe.throw(_("No such team or level."))
	member = _member(user)
	chosen = json.loads(member.teams)
	chosen.pop(team, None)
	if level:
		chosen[team] = level
	member.teams = json.dumps(chosen)
	_sync(member)
	return {"teams": chosen}


@frappe.whitelist(methods=["POST"])
def set_payroll(user: str, on: bool) -> dict:
	_allowed()
	if on and "hr" not in teams.available():
		frappe.throw(_("Payroll needs the HR app."))
	member = _member(user)
	member.payroll = int(on)
	_sync(member)
	return {"payroll": bool(on)}


@frappe.whitelist(methods=["POST"])
def set_limit(user: str, doctype: str, names: str | list[str]) -> dict:
	"""Limit a person to these companies, branches or warehouses; an empty list takes our limits of that kind away."""
	_allowed()
	names = frappe.parse_json(names)
	if doctype not in LIMITS or not isinstance(names, list) or not all(isinstance(n, str) for n in names):
		frappe.throw(_("No such limit."))
	for name in names:
		if not frappe.db.exists(doctype, name):
			frappe.throw(_("{0} {1} does not exist.").format(_(doctype), name))
	member = _member(user)
	if CARETAKERS & set(_roles_of(user)):
		frappe.throw(_("A person who looks after the system cannot be limited."))
	# a limit for one kind of record only, made by hand, is not ours and is no whole limit
	at = {"user": user, "allow": doctype, "apply_to_all_doctypes": 1}
	given = [tuple(row) for row in json.loads(member.limits_given)]
	has = set(frappe.get_all("User Permission", at, pluck="for_value"))
	for name in set(names) - has:
		frappe.get_doc({"doctype": "User Permission", **at, "for_value": name}).insert(
			ignore_permissions=True
		)
		given.append((doctype, name))
	for row in [row for row in given if row[0] == doctype and row[1] not in names]:
		for old in frappe.get_all("User Permission", {**at, "for_value": row[1]}, pluck="name"):
			frappe.delete_doc("User Permission", old, ignore_permissions=True)
		given.remove(row)
	member.limits_given = json.dumps(sorted(given))
	_save(member)
	return {"names": sorted(names)}


def forget(doc, method=None, *args) -> None:
	"""`on_trash` of User: a later person with the same address must not inherit the teams."""
	frappe.db.delete(DOCTYPE, {"name": doc.name})


def rename(doc, method=None, old=None, new=None, *args) -> None:
	"""`after_rename` of User. After a merge the person who stays keeps their own teams."""
	if not frappe.db.exists(DOCTYPE, old):
		return
	if frappe.db.exists(DOCTYPE, new):
		frappe.db.delete(DOCTYPE, {"name": old})
		return
	frappe.rename_doc(DOCTYPE, old, new, force=True, show_alert=False)
	frappe.db.set_value(DOCTYPE, new, "user", new)


def apply() -> None:
	"""After an update: an app that came or went can change what a choice gives. Idempotent."""
	for name in frappe.get_all(DOCTYPE, pluck="name", limit=0):
		if frappe.db.get_value("User", name, "enabled") and not frappe.db.exists(
			"User Role Profile", {"parent": name, "parenttype": "User"}
		):
			frappe.db.savepoint("my_teams")
			try:
				_sync(frappe.get_doc(DOCTYPE, name))
			except Exception as exc:  # one person's record must not stop an update
				frappe.db.rollback(save_point="my_teams")
				frappe.log_error(f"My Teams: {name}")
				print(f"My Teams: {name} keeps the access of before: {exc}")
