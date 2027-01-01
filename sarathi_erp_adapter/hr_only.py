# SPDX-License-Identifier: GPL-3.0-only
"""A client on the plan "Frappe HR" (P9-06): what ERPNext does beyond HR and payroll is refused, not only hidden.

HRMS cannot run without ERPNext, so ERPNext stays installed. Every ERPNext and India Compliance record type that is not in
KEEP is blocked through the hooks that also block a removed module (modules_state.py), so it cannot be opened, listed, searched
or reached through the API, whatever roles the person has. Reports are refused by `extensions/report_lock.py`, and the menus
leave ERPNext out through `extensions/menu_lock.py`. On every other plan nothing here does anything.

What it does not cover: helper functions of ERPNext that the browser can call and that ask for no permission. They have nothing to
show, because no record of these types can be made here.

Administrator is never refused: Frappe asks no permission of that account, which only Sarathi's team holds."""

import frappe

APPS = ("erpnext", "india_compliance")
CACHE = "sarathi_not_in_hr_plan"
MODULES = "sarathi_not_in_hr_plan_modules"

# What HR and payroll read or write in ERPNext. Child tables follow the types that use them.
KEEP = frozenset(
	{
		# the company and its people
		"Company",
		"Department",
		"Designation",
		"Branch",
		"Employee",
		"Employee Group",
		"Holiday List",
		"Terms and Conditions",
		# the books that salaries, advances and expense claims are posted to
		"Account",
		"Cost Center",
		"Fiscal Year",
		"Mode of Payment",
		"Bank",
		"Bank Account",
		"Journal Entry",
		"Payment Entry",
		"GL Entry",
		# time that is paid through a salary slip, and expenses booked on a project or a vehicle
		"Project",
		"Task",
		"Timesheet",
		"Activity Type",
		"Vehicle",
		"UOM",
	}
)

# ERPNext's own reports that read what HR and payroll wrote. All its others are refused, also those on a kept type: a balance
# sheet or a GST report is accounting, which this client did not buy.
KEEP_REPORTS = frozenset(
	{
		"General Ledger",
		"Daily Timesheet Summary",
		"Timesheet Billing Summary",
		"Project Summary",
		"Delayed Tasks Summary",
	}
)


def active() -> bool:
	return frappe.conf.get("sarathi_plan") == "hr"


def blocked_doctypes() -> set[str]:
	if not active():
		return set()
	found = getattr(frappe.local, CACHE, None)
	if found is None:
		found = set(frappe.cache.get_value(CACHE, _not_kept))
		setattr(frappe.local, CACHE, found)
	return found


def modules_of(apps) -> list[str]:
	"""The modules that these apps ship. Not asked of the Module Def records, because a client may change those."""
	here = frappe.get_all_apps()
	return [module for app in apps if app in here for module in frappe.get_module_list(app)]


def modules() -> list[str]:
	if getattr(frappe.local, MODULES, None) is None:
		setattr(frappe.local, MODULES, modules_of(APPS))
	return getattr(frappe.local, MODULES)


def _not_kept() -> list[str]:
	from frappe.model import table_fields

	candidates = set(frappe.get_all("DocType", {"module": ("in", modules())}, pluck="name")) - KEEP
	rows = set(frappe.get_all("DocType", {"istable": 1}, pluck="name"))
	tables = {"fieldtype": ("in", table_fields)}
	uses = frappe.get_all("DocField", tables, ["parent", "options"], as_list=True)
	uses += frappe.get_all("Custom Field", tables, ["dt", "options"], as_list=True)
	return sorted(
		candidates - {child for parent, child in uses if parent not in candidates and child in rows}
	)


def report_blocked(name: str) -> bool:
	if not active():
		return False
	report = frappe.get_cached_value("Report", name, ["ref_doctype", "module", "is_standard"], as_dict=True)
	if not report or name in KEEP_REPORTS:
		return False
	shipped = report.is_standard == "Yes" and report.module in modules()
	return shipped or report.ref_doctype in blocked_doctypes()


def forget() -> None:
	frappe.cache.delete_value(CACHE)
	setattr(frappe.local, CACHE, None)
	setattr(frappe.local, MODULES, None)


def hide_from_boot(bootinfo) -> None:
	"""The desk's search, home screen and side menus: Frappe fills them from roles, so leave out what is refused anyway."""
	if not active():
		return
	blocked = blocked_doctypes()
	for app in bootinfo.get("app_data") or []:
		if app["app_name"] in APPS:
			app.update(on_apps_screen=False, app_route="", desk_route="", dock=[])
	bootinfo["allowed_reports"] = {
		name: report
		for name, report in (bootinfo.get("allowed_reports") or {}).items()
		if not report_blocked(name)
	}

	def reachable(item) -> bool:
		kind, target = item.get("link_type"), item.get("link_to")
		if kind == "DocType":
			return target not in blocked
		return not (kind == "Report" and target and report_blocked(target))

	for sidebar in (bootinfo.get("module_sidebars") or {}).values():
		sidebar["items"] = [item for item in sidebar["items"] if reachable(item)]
	inside = {"module": ("in", modules())}
	pages = (bootinfo.get("workspaces") or {}).get(
		"pages"
	) or []  # a Workspace Manager is offered blocked modules too
	pages[:] = [page for page in pages if page["module"] not in inside["module"][1]]
	names = [n for n in frappe.get_all("DocType", {**inside, "istable": 0}, pluck="name") if n in blocked]
	names += frappe.get_all("Workspace", inside, pluck="name")
	bootinfo["sarathi_not_in_plan"] = [frappe.scrub(name).replace("_", "-") for name in names]
