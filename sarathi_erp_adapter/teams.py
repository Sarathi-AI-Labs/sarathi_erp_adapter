# SPDX-License-Identifier: GPL-3.0-only
"""Teams: what the people of a team may read and do (story P10-03).

Every team has a View role of ours. Work adds the standard role of ERPNext or Frappe HR, except for marketing: ERPNext's "Sales User"
can read stock, so marketing works with a role of ours. `apply()` runs on every fresh site and every migrate, after the roles.

Frappe copies a record type's standard rules when a role is added to it, and the copy then stops following ERPNext's updates. That
is why the record types are few and listed here, and why a test compares the copies with the standard rules.
"""

import json
from dataclasses import dataclass

VIEW, WORK = "View", "Work"
PAYROLL = "Sarathi Payroll View"
SALARIES = ("Salary Slip", "Payroll Entry")


@dataclass(frozen=True)
class Team:
	key: str
	label: str
	app: str  # without this app there is no such team
	view_role: str
	work_roles: tuple[str, ...]  # added to the View role; empty: this team can only be viewed
	reads: tuple[str, ...]
	writes: tuple[str, ...] = ()  # only for a work role of ours
	module: str = ""  # a plan that hides this module has no such team


# The order counts: a person of several teams lands on the page of the first.
TEAMS: dict[str, Team] = {
	team.key: team
	for team in (
		Team(
			"owner",
			"Owner",
			"erpnext",
			"Sarathi Owner View",
			(),
			(
				"Sales Order",
				"Sales Invoice",
				"Purchase Order",
				"Purchase Invoice",
				"Payment Entry",
				"Quotation",
				"Customer",
				"Supplier",
			),
		),
		Team(
			"production",
			"Production",
			"erpnext",
			"Sarathi Production View",
			("Manufacturing User",),
			("Work Order", "Production Plan", "Job Card", "BOM", "Workstation"),
			module="Manufacturing",
		),
		Team(
			"stock",
			"Stock",
			"erpnext",
			"Sarathi Stock View",
			("Stock User",),
			(
				"Bin",
				"Stock Ledger Entry",
				"Stock Entry",
				"Material Request",
				"Delivery Note",
				"Purchase Receipt",
				"Warehouse",
				"Purchase Order",  # receipts pending
				"Sales Order",  # deliveries pending; standard "Stock User" reads it too
			),
			module="Stock",
		),
		Team(
			"hr",
			"HR",
			"hrms",
			"Sarathi HR View",
			("HR User",),
			("Employee", "Leave Application", "Attendance", "Job Opening", "Job Applicant"),
		),
		Team(
			"marketing",
			"Marketing",
			"erpnext",
			"Sarathi Marketing View",
			("Sarathi Marketing",),
			("Lead", "Opportunity", "Campaign", "Email Campaign", "CRM Lead"),
			("Lead", "Opportunity", "Campaign", "Email Campaign", "CRM Lead"),
			module="CRM",
		),
	)
}


def available() -> list[str]:
	"""The teams this site can have, in order."""
	import frappe

	from sarathi_erp_adapter.plans import PLANS

	installed = frappe.get_installed_apps()
	plan = PLANS.get(frappe.conf.get("sarathi_plan"))
	hidden = plan.hidden_modules if plan else ()
	return [k for k, team in TEAMS.items() if team.app in installed and team.module not in hidden]


def _existing(doctypes) -> list[str]:
	import frappe

	return [d for d in doctypes if frappe.db.exists("DocType", d)]


def roles_for(key: str, level: str) -> list[str]:
	"""The roles a person of this team gets. The owner gets the View role of every team."""
	team = TEAMS[key]
	if key == "owner":
		return [TEAMS[k].view_role for k in available()]
	return [team.view_role, *(team.work_roles if level == WORK else ())]


def reads_of(key: str) -> list[str]:
	keys = available() if key == "owner" else [key]
	return _existing(d for k in keys for d in TEAMS[k].reads)


def role_names() -> list[str]:
	"""The roles this file owns."""
	own = [team.view_role for team in TEAMS.values()]
	return [*own, *(r for team in TEAMS.values() if team.writes for r in team.work_roles), PAYROLL]


def _rules() -> dict[tuple[str, str], dict]:
	"""(record type, role) -> what it allows, for the record types that exist here."""
	look = {"read": 1, "select": 1, "report": 1, "print": 1}
	wanted = {}
	for team in TEAMS.values():
		for doctype in _existing(team.reads):
			wanted[doctype, team.view_role] = look
		for doctype in _existing(team.writes):
			for role in team.work_roles:
				wanted[doctype, role] = {**look, "create": 1, "write": 1, "email": 1}
	for doctype in _existing(SALARIES):
		wanted[doctype, PAYROLL] = look
	return wanted


def changed_doctypes() -> list[str]:
	return sorted({doctype for doctype, _role in _rules()})


ALLOWED = (
	"read",
	"select",
	"report",
	"print",
	"create",
	"write",
	"email",
	"submit",
	"cancel",
	"delete",
	"amend",
	"export",
	"import",
	"share",
)


# Following the standard rules
# ----------------------------
# Adding a role to a record type makes Frappe copy its rules and ignore the standard ones from then on. So we remember the standard
# rules as they were copied; when a new version changes one, the copy follows, unless the customer has set something else there.

STORE = "Sarathi Team Rules"


def _key(row) -> str:
	return f"{row.role}|{row.permlevel or 0}|{row.if_owner or 0}"


def _rows(table: str, doctype: str) -> list:
	import frappe

	return frappe.get_all(
		table,
		{"parent": doctype},
		["name", "role", "permlevel", "if_owner", *ALLOWED],
		order_by="idx",
		limit=0,
	)


def _standard(doctype: str) -> dict[str, list[int]]:
	return {_key(row): [int(row[k] or 0) for k in ALLOWED] for row in _rows("DocPerm", doctype)}


def _remembered() -> dict[str, dict[str, list[int]]]:
	import frappe

	return json.loads(frappe.db.get_single_value(STORE, "standard") or "{}")


def _remember(rules: dict) -> None:
	import frappe

	frappe.db.set_single_value(STORE, "standard", json.dumps(rules, sort_keys=True))


def _insert(doctype: str, key: str, values: list[int]) -> None:
	import frappe

	role, permlevel, if_owner = key.split("|")
	frappe.get_doc(
		{
			"doctype": "Custom DocPerm",
			"parent": doctype,
			"parenttype": "DocType",
			"parentfield": "permissions",
			"role": role,
			"permlevel": int(permlevel),
			"if_owner": int(if_owner),
			**dict(zip(ALLOWED, values, strict=True)),
		}
	).insert(ignore_permissions=True)


def _follow(doctype: str, old: dict, new: dict) -> None:
	"""Bring what changed in the standard rules since `old` into the copy."""
	import frappe

	copy = {_key(row): row for row in _rows("Custom DocPerm", doctype)}
	for key in sorted(old.keys() | new.keys()):
		if old.get(key) == new.get(key):
			continue
		row = copy.get(key)
		here = [int(row[k] or 0) for k in ALLOWED] if row else None
		if here == new.get(key):
			continue
		if here != old.get(key):
			print(f"{doctype}: the standard rule {key} changed, and the customer's own rule stays")
		elif key not in new:
			frappe.db.delete("Custom DocPerm", {"name": row.name})
		elif row:
			frappe.db.set_value("Custom DocPerm", row.name, dict(zip(ALLOWED, new[key], strict=True)))
		else:
			_insert(doctype, key, new[key])
	frappe.clear_cache(doctype=doctype)


def _copy_standard_rules() -> None:
	import frappe
	from frappe.permissions import setup_custom_perms

	before = _remembered()
	remembered = dict(before)
	for doctype in changed_doctypes():
		setup_custom_perms(doctype)
		now, old = _standard(doctype), before.get(doctype)
		if old is None:
			# copied by somebody else before: what differs from the standard is the customer's own and stays
			copy = {
				_key(row): [int(row[k] or 0) for k in ALLOWED] for row in _rows("Custom DocPerm", doctype)
			}
			old = {key: values for key, values in now.items() if copy.get(key) == values}
		elif old != now:
			_follow(doctype, old, now)
			old = now
		remembered[doctype] = old
	if remembered != before:
		_remember(remembered)


def apply() -> None:
	"""Our roles' rules, and nobody else's. Idempotent."""
	import frappe

	_copy_standard_rules()
	for (doctype, role), allows in _rules().items():
		values = {key: allows.get(key, 0) for key in ALLOWED}
		at = {"parent": doctype, "role": role, "permlevel": 0, "if_owner": 0}
		current = frappe.db.get_value("Custom DocPerm", at, ["name", *ALLOWED], as_dict=True)
		if current and all(current[k] == v for k, v in values.items()):
			continue
		if current:
			frappe.db.set_value("Custom DocPerm", current.name, values)
		else:
			_insert(doctype, f"{role}|0|0", list(values.values()))
		frappe.clear_cache(doctype=doctype)
