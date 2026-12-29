# SPDX-License-Identifier: GPL-3.0-only
"""Custom Fields, defined in Python (story P1-08, architecture section 4.3).

Every Custom Field the adapter adds is listed in `CUSTOM_FIELDS` and nowhere else. `apply()` runs from `install.setup()`, so
it runs on every fresh site and on every migrate: a missing or changed field is put back, and a field that is already right
is left alone (no save, so no new `modified`). All field names start with `sarathi_`.

Fields on the documents Sarathi Core can create as drafts (money, stock and tax, architecture section 5.4): a marker that
the draft came from Core, and the idempotency key of the command that created it.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

DRAFTED_BY_CORE = (
	"Sales Invoice",
	"Purchase Invoice",
	"Purchase Order",
	"Journal Entry",
	"Payment Entry",
	"Stock Entry",
	"Work Order",
)


def _core_fields() -> list[dict]:
	return [
		{
			"fieldname": "sarathi_section",
			"fieldtype": "Section Break",
			"label": "Sarathi",
			"collapsible": 1,
		},
		{
			"fieldname": "sarathi_created_by_core",
			"fieldtype": "Check",
			"label": "Created by Sarathi Core",
			"read_only": 1,
			"print_hide": 1,
			"no_copy": 1,
		},
		{
			"fieldname": "sarathi_command_id",
			"fieldtype": "Data",
			"label": "Sarathi Command ID",
			"read_only": 1,
			"print_hide": 1,
			"no_copy": 1,
		},
	]


CUSTOM_FIELDS: dict[str, list[dict]] = {doctype: _core_fields() for doctype in DRAFTED_BY_CORE}


def _needs_saving(doctype: str, df: dict) -> bool:
	existing = frappe.db.get_value("Custom Field", f"{doctype}-{df['fieldname']}", list(df), as_dict=True)
	if not existing:
		return True
	return any(
		existing[key] != value and not (existing[key] in (None, "") and value in (None, "", 0))
		for key, value in df.items()
	)


def apply() -> None:
	pending: dict[str, list[dict]] = {}
	for doctype, fields in CUSTOM_FIELDS.items():
		if not frappe.db.exists("DocType", doctype):  # an app that is not installed: nothing to extend
			continue
		changed = [df for df in fields if _needs_saving(doctype, df)]
		if changed:
			pending[doctype] = changed
	if pending:
		create_custom_fields(pending, update=True)
