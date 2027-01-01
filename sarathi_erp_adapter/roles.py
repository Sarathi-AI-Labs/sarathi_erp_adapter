# SPDX-License-Identifier: GPL-3.0-only
"""Roles the adapter owns, created by idempotent Python (story P1-10, architecture section 4.3).

`apply()` runs from `install.setup()`: on every fresh site and every migrate. A missing role is created, a role whose settings
were changed is put back, and a correct one is left alone (no save, so no new `modified`).

"Sarathi Automation" is the least-privilege role of the per-tenant Core service user (architecture section 5.4). It starts with
no permissions at all and no desk access; each command that needs a permission grants it explicitly in its own story.
"""

import frappe

from sarathi_erp_adapter import teams

ROLES: dict[str, dict] = {
	"Sarathi Automation": {"desk_access": 0, "disabled": 0},
	"Sarathi Support": {"desk_access": 1, "disabled": 0},  # the outbox screen (P4-05); read and replay only
	"Sarathi Account Owner": {
		"desk_access": 1,
		"disabled": 0,
	},  # My Modules (P8-06): the customer's own decision maker
	# The teams (P10-03); what they may read is in teams.py
	**{name: {"desk_access": 1, "disabled": 0} for name in teams.role_names()},
	"Sarathi Operator": {
		"desk_access": 1,
		"disabled": 0,
	},  # Sarathi's team on the admin site (P9-10); useless elsewhere
}


def apply() -> None:
	for name, values in ROLES.items():
		if not frappe.db.exists("Role", name):
			frappe.get_doc({"doctype": "Role", "role_name": name, **values}).insert(ignore_permissions=True)
			continue
		current = frappe.db.get_value("Role", name, list(values), as_dict=True)
		if any(current[key] != value for key, value in values.items()):
			frappe.db.set_value("Role", name, values)
