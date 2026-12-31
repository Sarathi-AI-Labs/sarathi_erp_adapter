# SPDX-License-Identifier: GPL-3.0-only
"""Plans, add-ons and the optional-app guard (story P1-11, architecture section 4.4).

A tenant's plan and add-ons live in its site config, set by whoever creates the tenant:

    bench --site <site> set-config sarathi_plan lite            # lite, manufacturing or hr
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
	addons: tuple[str, ...] = ()  # the add-ons that belong to the plan itself


@dataclass(frozen=True)
class Addon:
	key: str
	label: str
	app: str
	modules: tuple[str, ...]


PLANS: dict[str, Plan] = {
	"lite": Plan("lite", "Sarathi Books", BOOKS_APPS, ("Manufacturing", "Quality Management")),
	"manufacturing": Plan("manufacturing", "Sarathi Manufacturing", BOOKS_APPS, ()),
	# HR and payroll only (P9-06). ERPNext is there because HRMS needs it; hr_only.py refuses the rest of it.
	"hr": Plan("hr", "Frappe HR", BOOKS_APPS, ("Manufacturing", "Quality Management"), ("hr_payroll",)),
}

# HR and payroll is installed only for tenants who buy it (hrms), on the base image. Sales CRM (`crm`) and Customer Support
# (`helpdesk`) are AGPL apps that exist on the suite image only (story P5-10 approved them, P5-14 adds them here), and so is Team Chat
# (`raven`, v3.3.0's modules): a tenant that
# buys one lives on a suite server, and `sarathi_agpl_adapter` is installed with them. Their modules are the ones in the apps' own
# modules.txt (CRM v16.10.0: FCRM, Lead Syncing, Domain Enrichment; Helpdesk v16.3.0: Helpdesk).
ADDONS: dict[str, Addon] = {
	# HRMS v16 has no workspace in the "HR" module: its workspaces sit in these modules (issue 160). A test compares the list with the
	# installed HRMS, so a release that adds a module fails it.
	"hr_payroll": Addon(
		"hr_payroll",
		"HR & Payroll",
		"hrms",
		(
			"HR",
			"Payroll",
			"Leaves",
			"Recruitment",
			"Expenses",
			"Shift and Attendance",
			"Performance",
			"Tax and Benefits",
			"Tenure",
			"HR Setup",
		),
	),
	"crm": Addon("crm", "Sales CRM", "crm", ("FCRM", "Lead Syncing", "Domain Enrichment")),
	# Calling can be bought alone, and Customer Support needs it, so it comes before it. It hides nothing: a site that has Calling only
	# because of Customer Support may not have it in its add-ons.
	"telephony": Addon("telephony", "Calling", "telephony", ()),
	"helpdesk": Addon("helpdesk", "Customer Support", "helpdesk", ("Helpdesk",)),
	"raven": Addon(
		"raven",
		"Team Chat",
		"raven",
		(
			"Raven",
			"Raven Messaging",
			"Raven Channel Management",
			"Raven Bot",
			"Raven Integrations",
			"Raven AI",
		),
	),
}

# The add-ons that need a suite server, and every app that exists on the suite image only.
SUITE_ADDONS = ("crm", "helpdesk", "raven", "telephony")
AGPL_ADAPTER = "sarathi_agpl_adapter"
SUITE_ONLY_APPS = ("crm", "helpdesk", "raven", "telephony", AGPL_ADAPTER)


def needs_suite(addons: list[str] | tuple[str, ...]) -> bool:
	"""True if any of the add-ons is an AGPL one, so the tenant must be on a suite server (never a base server)."""
	return any(a in SUITE_ADDONS for a in addons)


def apps_for(plan: str, addons: list[str] | tuple[str, ...] = ()) -> list[str]:
	"""The apps a tenant on `plan` with `addons` has installed, in install order."""
	if plan not in PLANS:
		raise ValueError(f"unknown plan {plan!r}; expected one of {', '.join(PLANS)}")
	unknown = [a for a in addons if a not in ADDONS]
	if unknown:
		raise ValueError(f"unknown add-on {unknown[0]!r}; expected one of {', '.join(ADDONS)}")
	chosen = [
		key for key in ADDONS if key in addons or key in PLANS[plan].addons
	]  # the add-on table's order, whatever order they were given in
	apps = [*PLANS[plan].apps, *(ADDONS[key].app for key in chosen)]
	if needs_suite(chosen):
		apps.append(AGPL_ADAPTER)  # last: it adapts the optional apps, so they are installed first
	return apps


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

	from sarathi_erp_adapter import hr_only

	hr_only.forget()
	plan = frappe.conf.get("sarathi_plan")
	if plan not in PLANS:
		return  # unset or unknown: leave the site as it is
	# an add-on the customer removed stays hidden, although they still have it (modules_state.py)
	enabled = {*PLANS[plan].addons, *(frappe.conf.get("sarathi_addons") or [])} - set(
		frappe.conf.get("sarathi_removed_modules") or {}
	)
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
