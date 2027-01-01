# SPDX-License-Identifier: GPL-3.0-only
"""Shared cards, charts and dashboards change only through product updates (P10-02).

A customer's setup must be the same after an update or on a new server, so these records are not edited on the site. Installing,
updating and the setup wizard may write them, and so may code of ours inside `product_change()`. Records a customer made before
stay as they are and keep working.
"""

from contextlib import contextmanager

import frappe
from frappe import _

from sarathi_erp_adapter import teams

LOCKED = ("Dashboard Chart", "Number Card", "Dashboard")
PAGES = ("Workspace", "Custom Workspace")
PREFIX = "Sarathi"
# Set by Frappe itself. `in_import` is not here: a person's own data import sets it too.
BY_FRAPPE = ("in_install", "in_migrate", "in_patch", "in_uninstall", "in_setup_wizard")
OURS = "sarathi_product_change"


@contextmanager
def product_change():
	"""Let our own code write the locked records."""
	before = frappe.flags.get(OURS)
	frappe.flags[OURS] = True
	try:
		yield
	finally:
		frappe.flags[OURS] = before


def refuse(doc, method=None, *args) -> None:
	if any(frappe.flags.get(flag) for flag in (*BY_FRAPPE, OURS)):
		return
	frappe.throw(
		_("Shared dashboards are changed by the Sarathi team. Please send them your request."),
		frappe.PermissionError,
	)


def _team_page(doc) -> bool:
	"""A page of ours, or what a site stores on top of it. Other pages stay the customer's own business."""
	names = {doc.get("name"), doc.get("workspace"), doc.get("parent")}
	return bool(names & {f"{PREFIX} {team.label}" for team in teams.TEAMS.values()})


def refuse_page(doc, method=None, *args) -> None:
	if _team_page(doc):
		refuse(doc)


def refuse_row(doc, method=None, *args) -> None:
	"""The same for one row of such a record: Frappe can write a row without saving the record."""
	if doc.get("parenttype") in LOCKED or (doc.get("parenttype") in PAGES and _team_page(doc)):
		refuse(doc)
