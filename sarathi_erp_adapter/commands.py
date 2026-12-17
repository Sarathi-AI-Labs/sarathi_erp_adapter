# SPDX-License-Identifier: GPL-3.0-only
"""Bench commands of the Sarathi ERP adapter (found by bench in `<app>.commands.commands`)."""

import sys

import click
import frappe
from frappe.commands import get_site, pass_context


@click.command("sarathi-check-ui-scripts")
@pass_context
def check_ui_scripts(context):
	"""Fail if a Server Script or Client Script record exists on the site (story P1-09)."""
	from sarathi_erp_adapter import guards

	site = get_site(context)
	frappe.init(site)
	frappe.connect()
	try:
		found = guards.find_ui_scripts()
	finally:
		frappe.destroy()
	if found:
		click.echo(guards.report(found))
		sys.exit(1)
	click.echo(f"{site}: no Server Scripts or Client Scripts.")


commands = [check_ui_scripts]
