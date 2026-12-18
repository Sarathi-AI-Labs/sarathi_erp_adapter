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


@click.command("sarathi-sanitize-staging")
@click.option(
	"--salt", envvar="SARATHI_SANITIZE_SALT", help="Masking salt (default: a new random one per run)"
)
@pass_context
def sanitize_staging(context, salt=None):
	"""Clean a restored staging copy: remove credentials and mask personal data (story P2-10, section 12.4).

	Refuses unless the site's config has sarathi_staging, pause_scheduler, mute_emails and maintenance_mode set."""
	from sarathi_erp_adapter import staging

	site = get_site(context)
	frappe.init(site)
	frappe.connect()
	frappe.set_user("Administrator")
	try:
		report = staging.sanitize(salt)
	except staging.Refused as exc:
		click.echo(f"REFUSED {exc}")
		sys.exit(1)
	finally:
		frappe.destroy()
	for key, value in report.items():
		click.echo(f"  {key}: {value}")
	click.echo(f"{site}: credentials removed and personal data masked.")


commands = [check_ui_scripts, sanitize_staging]
