# SPDX-License-Identifier: GPL-3.0-only
"""Modules on and off, with their data kept (P8-05).

A module is Never added, On or Removed. Removing it takes its apps off Frappe's list of installed apps, which ends its hooks, scheduled
jobs, web pages and API; nothing is deleted. Its DocTypes stay in the database, so this file also blocks its records, reports and
workspaces for everybody but Administrator. No app is ever uninstalled, and a Removed module is never installed again.

A migrate deletes the definitions of apps that are not on the list. Every migrate must therefore run between `before_safe_migrate` and
`after_safe_migrate`: removed modules are on the list while it runs, so their data is brought up to date like the rest.

What is needed to put a module back is in the site config (`sarathi_removed_modules`), which is in every backup and can be read before a
migrate. The commands that call this, with a backup, maintenance mode and a restart around it, are the platform's (`make module-remove`).
"""

from dataclasses import dataclass

import frappe
from frappe.utils import cint

from sarathi_erp_adapter import hr_only
from sarathi_erp_adapter.plans import PLANS

KEY = "sarathi_removed_modules"
AGPL_ADAPTER = "sarathi_agpl_adapter"
ON, REMOVED, NEVER = "On", "Removed", "Never added"


@dataclass(frozen=True)
class Module:
	label: str
	app: str
	full_build: bool = False
	needed_by: tuple[str, ...] = ()


MODULES = {
	"hr_payroll": Module("HR & Payroll", "hrms"),
	"whatsapp": Module("WhatsApp", "whatsapp"),
	"crm": Module("Sales CRM", "crm", True),
	"helpdesk": Module("Customer Support", "helpdesk", True),
	"telephony": Module("Calling", "telephony", True, ("helpdesk",)),
	"raven": Module("Team Chat", "raven", True),
}


# Which apps, and where: no database
# ----------------------------------


def states_of(installed: list[str], removed: dict) -> dict[str, str]:
	return {k: REMOVED if k in removed else ON if m.app in installed else NEVER for k, m in MODULES.items()}


def apps_to_take_off(key: str, installed: list[str]) -> list[str]:
	"""Dependents first. The AGPL adapter leaves with the last module of the full build."""
	if key not in MODULES:
		raise ValueError(f"unknown module {key!r}; expected one of {', '.join(MODULES)}")
	module = MODULES[key]
	for other in module.needed_by:
		if MODULES[other].app in installed:
			raise ValueError(
				f"{MODULES[other].label} needs {module.label}: remove {MODULES[other].label} first"
			)
	others = [m.app for k, m in MODULES.items() if k != key and m.full_build and m.app in installed]
	if module.full_build and not others and AGPL_ADAPTER in installed:
		return [AGPL_ADAPTER, module.app]
	return [module.app]


def places(installed: list[str], apps: list[str]) -> dict[str, list[str]]:
	"""For each app, the apps before it: the order of the list is the order in which hooks run."""
	return {app: installed[: installed.index(app)] for app in apps}


def with_apps(installed: list[str], where: dict[str, list[str]]) -> list[str]:
	"""`installed` with the apps back in their old places."""
	result = list(installed)
	for app in sorted(where, key=lambda a: len(where[a])):
		if app not in result:
			last = max((result.index(a) for a in where[app] if a in result), default=len(result) - 1)
			result.insert(last + 1, app)
	return result


# The state
# ---------


def _installed() -> list[str]:
	"""A copy: Frappe hands out its cached list and changes that same list when an app is taken off."""
	return list(frappe.get_installed_apps())


def hosted() -> bool:
	"""A client's site on a server of Sarathi with several clients (P9-07): Sarathi changes its apps and installs its updates."""
	return bool(cint(frappe.conf.get("sarathi_hosted")))


def removed() -> dict:
	return frappe.conf.get(KEY) or {}


def states() -> dict[str, str]:
	return states_of(_installed(), removed())


def _save(records: dict) -> None:
	from frappe.installer import update_site_config

	update_site_config(KEY, records or "None", validate=False)  # "None" takes the key out
	if records:
		frappe.local.conf[KEY] = records
	else:
		frappe.local.conf.pop(KEY, None)


def _set_installed(apps: list[str]) -> None:
	from frappe.installer import add_to_installed_apps, remove_from_installed_apps

	now = _installed()
	for app in [a for a in now if a not in apps]:
		remove_from_installed_apps(app)
	for app in [a for a in apps if a not in now]:
		add_to_installed_apps(app)
	frappe.db.set_global("installed_apps", frappe.as_json(apps, indent=None))
	frappe.db.commit()
	_forget()


def _forget() -> None:
	frappe.clear_cache()
	frappe.cache.delete_value("sarathi_removed_doctypes")
	hr_only.forget()
	frappe.local.doc_events_hooks = None
	frappe.local.sarathi_removed_doctypes = None


def _sync_jobs() -> None:
	from frappe.core.doctype.scheduled_job_type.scheduled_job_type import sync_jobs

	sync_jobs()


def _modules_of(apps: list[str]) -> list[str]:
	return frappe.get_all("Module Def", {"app_name": ("in", apps)}, pluck="name")


def _hide(apps: list[str]) -> dict[str, list[str]]:
	"""Hide the module's workspaces and switch off its reports; returns what was changed, so the customer's own choices stay."""
	modules = _modules_of(apps)
	doctypes = frappe.get_all("DocType", {"module": ("in", modules)}, pluck="name")
	workspaces = frappe.get_all("Workspace", {"module": ("in", modules), "is_hidden": 0}, pluck="name")
	# An SQL report reads the tables itself and never asks for permission on a record.
	reports = frappe.get_all(
		"Report",
		{"disabled": 0},
		or_filters={"module": ("in", modules), "ref_doctype": ("in", doctypes)},
		pluck="name",
	)
	for name in workspaces:
		frappe.db.set_value("Workspace", name, "is_hidden", 1, update_modified=False)
	for name in reports:
		frappe.db.set_value("Report", name, "disabled", 1, update_modified=False)
	return {"workspaces": workspaces, "reports": reports}


def _show(record: dict) -> None:
	for doctype, field, key in (("Workspace", "is_hidden", "workspaces"), ("Report", "disabled", "reports")):
		for name in record.get(key, []):
			frappe.db.set_value(doctype, name, field, 0, update_modified=False)


def _stopped_jobs(apps: list[str]) -> list[str]:
	jobs = frappe.get_all("Scheduled Job Type", {"stopped": 1}, pluck="method")
	return [m for m in jobs if m and m.split(".")[0] in apps]


def drop_waiting_jobs(apps: list[str], queues, site: str) -> int:
	"""Jobs of the module that wait in the queue would fail once its code may not be called."""
	dropped = 0
	for queue in queues:
		for job in queue.jobs:
			method = (job.kwargs or {}).get("method")
			path = method if isinstance(method, str) else getattr(method, "__module__", "") or ""
			if (job.kwargs or {}).get("site") == site and path.split(".")[0] in apps:
				job.delete()
				dropped += 1
	return dropped


# Off, on, and around a migrate
# -----------------------------


def plan_made_of(key: str) -> str | None:
	"""The name of the site's plan, when this module is part of the plan itself."""
	plan = PLANS.get(frappe.conf.get("sarathi_plan"))
	return plan.label if plan and key in plan.addons else None


def take_off(key: str) -> dict:
	from frappe.utils.background_jobs import get_queues

	before = _installed()
	state = states_of(before, removed()).get(key)
	if state == REMOVED:
		return {"message": f"{MODULES[key].label} is already removed", "changed": False}
	if state == NEVER:
		return {"message": f"{MODULES[key].label} was never added", "changed": False}
	if plan := plan_made_of(key):
		raise ValueError(f"{MODULES[key].label} cannot be removed: it is what the plan {plan} is made of")
	apps = apps_to_take_off(key, before)
	record = {"places": places(before, apps), "stopped": _stopped_jobs(apps), **_hide(apps)}
	try:
		_save({**removed(), key: record})
		_set_installed([a for a in before if a not in apps])
		_sync_jobs()
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		_return(key, record)
		raise
	drop_waiting_jobs(apps, get_queues(), frappe.local.site)
	return {"message": f"{MODULES[key].label} is removed; its data is kept", "changed": True}


def _return(key: str, record: dict) -> None:
	_save({k: v for k, v in removed().items() if k != key})
	_set_installed(with_apps(_installed(), record["places"]))
	_show(record)
	_sync_jobs()
	for method in record["stopped"]:
		frappe.db.set_value("Scheduled Job Type", {"method": method}, "stopped", 1)
	frappe.db.commit()


def put_back(key: str) -> dict:
	state = states().get(key)
	if state == ON:
		return {"message": f"{MODULES[key].label} is already on", "changed": False}
	if state != REMOVED:
		raise ValueError(f"{key} was never on this site: it must be installed, not put back")
	for needed, module in MODULES.items():
		if key in module.needed_by and states()[needed] == REMOVED:
			put_back(needed)  # Helpdesk cannot run without Calling
	record = dict(removed()[key])
	# The AGPL adapter may have left with another module, which stays off.
	if MODULES[key].full_build:
		for other in removed().values():
			if AGPL_ADAPTER in other["places"]:
				record["places"] = {**record["places"], AGPL_ADAPTER: other["places"][AGPL_ADAPTER]}
	_return(key, record)
	return {"message": f"{MODULES[key].label} is on again", "changed": True}


def before_safe_migrate() -> None:
	"""Removed modules go back on the list. Their record stays, so they stay blocked, and a failed migrate can be repeated."""
	where = {app: before for record in removed().values() for app, before in record["places"].items()}
	if where:
		_set_installed(with_apps(_installed(), where))


def after_safe_migrate() -> None:
	records = removed()
	if not records:
		return
	installed = _installed()
	on = [m.app for k, m in MODULES.items() if k not in records and m.full_build and m.app in installed]
	off = {app for record in records.values() for app in record["places"]} - ({AGPL_ADAPTER} if on else set())
	updated = {}
	for key, record in records.items():
		new = _hide([a for a in record["places"] if a in off])  # what this version added
		updated[key] = {**record, **{k: sorted({*record.get(k, []), *new[k]}) for k in new}}
	_save(updated)
	_set_installed([a for a in installed if a not in off])
	_sync_jobs()
	frappe.db.commit()


# For the platform's commands
# ---------------------------


def overview() -> dict:
	"""Every module with its state and how many records it holds."""
	result = {}
	for key, state in states().items():
		doctypes = frappe.get_all(
			"DocType",
			{"module": ("in", _modules_of([MODULES[key].app])), "issingle": 0, "istable": 0, "is_virtual": 0},
			pluck="name",
		)
		count = sum(frappe.db.count(d) for d in doctypes if frappe.db.table_exists(d))
		result[key] = {"label": MODULES[key].label, "state": state, "records": count}
	return result


def check(key: str, state: str) -> dict:
	"""After a change and before the site opens: the module is what it should be, and ERPNext's lists, forms and print work."""
	if states()[key] != state:
		frappe.throw(f"{MODULES[key].label} is {states()[key]}, not {state}")
	if state == REMOVED:
		left = [
			j
			for j in frappe.get_all("Scheduled Job Type", pluck="method")
			if (j or "").split(".")[0] == MODULES[key].app
		]
		if left:
			frappe.throw(f"{MODULES[key].label} still has scheduled jobs: {', '.join(left)}")
	opened = 0
	for doctype in ("Customer", "Item", "Employee", "Sales Invoice"):
		for name in frappe.get_list(doctype, pluck="name", limit=1):
			frappe.get_doc(doctype, name)
			frappe.get_print(doctype, name)
			opened += 1
	return {"opened": opened}


# Blocking the records of removed modules (hooks)
# -----------------------------------------------


def removed_doctypes() -> set[str]:
	found = getattr(frappe.local, "sarathi_removed_doctypes", None)
	if found is None:
		apps = [MODULES[key].app for key in removed()]
		found = frappe.local.sarathi_removed_doctypes = set(
			frappe.cache.get_value(
				"sarathi_removed_doctypes",
				lambda: frappe.get_all("DocType", {"module": ("in", _modules_of(apps))}, pluck="name"),
			)
		)
	return found


def is_blocked(doctype: str | None) -> bool:
	"""Whether nobody on this site may use it: it is of a removed module, or an HR-only client did not buy it."""
	return bool(removed() and doctype in removed_doctypes()) or doctype in hr_only.blocked_doctypes()


def has_permission(doc, ptype=None, user=None, debug=False) -> bool:
	if not is_blocked(doc.doctype):
		return True
	from frappe.permissions import push_perm_check_log

	push_perm_check_log(frappe._("This module is switched off or not part of your plan"), debug=debug)
	return False


def list_condition(user=None, doctype=None) -> str:
	return "1=0" if is_blocked(doctype) else ""


def hide_from_boot(bootinfo) -> None:
	"""The desk's search offers the lists a user may read; leave out those of removed modules."""
	if not removed() and not hr_only.active():
		return
	for field, value in list((bootinfo.get("user") or {}).items()):
		if isinstance(value, list) and field.startswith(("can_", "all_read")):
			bootinfo.user[field] = [d for d in value if not is_blocked(d)]
	# address -> module, for the desk's "switched off" message (public/js/switched_off.js)
	addresses = {}
	for key, kept in removed().items():
		inside = {"module": ("in", _modules_of([MODULES[key].app]))}
		names = frappe.get_all("DocType", {**inside, "istable": 0}, pluck="name")
		names += frappe.get_all("Page", inside, pluck="name") + list(kept.get("workspaces") or [])
		addresses |= {frappe.scrub(name).replace("_", "-"): MODULES[key].label for name in names}
	bootinfo["sarathi_switched_off"] = addresses
