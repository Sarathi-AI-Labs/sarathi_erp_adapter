# SPDX-License-Identifier: GPL-3.0-only
"""Guards that fail loudly when a site breaks a Sarathi rule (story P1-09, architecture section 4.3).

Server Scripts and Client Scripts typed in the UI are not allowed in production: they are code that Git and review never saw.
Everything goes through the adapter. Run on any site with:

    bench --site <site> sarathi-check-ui-scripts

It names every script it finds and exits with status 1. (`bench execute` is no use here: it hides the real error of a
function that raises.)
"""

import frappe

SCRIPT_DOCTYPES = ("Server Script", "Client Script")


def find_ui_scripts() -> list[tuple[str, str]]:
	"""Every (DocType, name) of a script record on the site, whether enabled or not."""
	found = []
	for doctype in SCRIPT_DOCTYPES:
		if frappe.db.exists("DocType", doctype):
			found += [(doctype, name) for name in frappe.get_all(doctype, pluck="name", order_by="name")]
	return found


def report(found: list[tuple[str, str]]) -> str:
	if not found:
		return ""
	listing = ", ".join(f"{doctype} '{name}'" for doctype, name in found)
	return (
		f"Scripts typed in the UI are not allowed ({len(found)} found): {listing}. "
		"Move the behaviour into the adapter, then delete the records."
	)


def check_no_ui_scripts() -> None:
	found = find_ui_scripts()
	if found:
		frappe.throw(report(found))
