# SPDX-License-Identifier: GPL-3.0-only
"""Plans, add-ons and the optional-app guard (story P1-11, architecture section 4.4).

A tenant's plan and add-ons live in its site config, set by whoever creates the tenant:

    bench --site <site> set-config sarathi_plan lite            # lite or manufacturing
    bench --site <site> set-config sarathi_addons '["hr_payroll"]' --parse

`apply()` runs from `install.setup()` on every fresh site and every migrate. It *hides* what the tenant did not buy (the
Workspaces of those modules); it never uninstalls an app. Removing an add-on means hiding it, and an app is only uninstalled
if the customer confirms in writing after a backup, by a person, never by a script. With no plan set, nothing is hidden.

This part of the file is plain data and imports nothing from Frappe, because the platform repo reads it to keep its own plan
table identical. Frappe is imported inside the functions.
"""

from dataclasses import dataclass

BOOKS_APPS = ("erpnext", "india_compliance", "whatsapp", "sarathi_erp_adapter")


@dataclass(frozen=True)
class Plan:
	name: str
	label: str
	apps: tuple[str, ...]
	hidden_modules: tuple[str, ...]  # ERPNext modules this plan does not include


@dataclass(frozen=True)
class Addon:
	key: str
	label: str
	app: str
	modules: tuple[str, ...]


PLANS: dict[str, Plan] = {
	"lite": Plan("lite", "Sarathi Books", BOOKS_APPS, ("Manufacturing", "Quality Management")),
	"manufacturing": Plan("manufacturing", "Sarathi Manufacturing", BOOKS_APPS, ()),
}

# HR and payroll is installed only for tenants who buy it (hrms). Sales CRM, Customer Support and Team Chat are AGPL apps
# on the suite image and are out of scope until the licence decision (story P5-10).
ADDONS: dict[str, Addon] = {
	# HRMS v16 has no workspace in the "HR" module: its workspaces sit in these modules (issue 160). A test compares the list with the
	# installed HRMS, so a release that adds a module fails it.
	"hr_payroll": Addon("hr_payroll", "HR & Payroll", "hrms", ("HR", "Payroll", "Leaves", "Recruitment", "Expenses", "Shift and Attendance",
	                                                          "Performance", "Tax and Benefits", "Tenure", "HR Setup")),
}


def apps_for(plan: str, addons: list[str] | tuple[str, ...] = ()) -> list[str]:
	"""The apps a tenant on `plan` with `addons` has installed, in install order."""
	if plan not in PLANS:
		raise ValueError(f"unknown plan {plan!r}; expected one of {', '.join(PLANS)}")
	unknown = [a for a in addons if a not in ADDONS]
	if unknown:
		raise ValueError(f"unknown add-on {unknown[0]!r}; expected one of {', '.join(ADDONS)}")
	return [*PLANS[plan].apps, *(ADDONS[a].app for a in addons)]


def app_installed(app: str) -> bool:
	"""True if `app` is installed on this site. Check this before importing an optional app."""
	import frappe

	return app in frappe.get_installed_apps()


def import_optional(app: str, module: str):
	"""Import `module` of an optional `app` only if the app is installed on this site; otherwise return None and import nothing.
	Always call this inside a function, never at the top of a file."""
	if not app_installed(app):
		return None
	import importlib

	return importlib.import_module(module)


def _set_modules_hidden(modules: set[str], hidden: int) -> None:
	import frappe

	if not modules:
		return
	for name, current in frappe.get_all(
		"Workspace", filters={"module": ["in", sorted(modules)]}, fields=["name", "is_hidden"], as_list=True
	):
		if current != hidden:
			frappe.db.set_value("Workspace", name, "is_hidden", hidden)


def apply() -> None:
	import frappe

	plan = frappe.conf.get("sarathi_plan")
	if plan not in PLANS:
		return  # unset or unknown: leave the site as it is
	enabled = set(frappe.conf.get("sarathi_addons") or [])
	hidden = set(PLANS[plan].hidden_modules)
	managed = {
		m for p in PLANS.values() for m in p.hidden_modules
	}  # every module any plan or add-on can hide
	for key, addon in ADDONS.items():
		managed |= set(addon.modules)
		if key not in enabled:
			hidden |= set(addon.modules)
	_set_modules_hidden(hidden, 1)
	_set_modules_hidden(managed - hidden, 0)
	frappe.clear_cache()
