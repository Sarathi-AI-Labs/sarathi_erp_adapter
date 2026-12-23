# SPDX-License-Identifier: GPL-3.0-only
"""The Core service user `sarathi-core@<site>` and the permissions its role is granted (story P4-12, architecture section 5.4).

`apply()` runs from `install.setup()` on every install and migrate and is safe to repeat. The user has only the role
"Sarathi Automation" (no desk access, no other roles) and a random password nobody knows; it is never used to log in, only as the
identity autonomous commands run as. The role starts with no permissions (roles.py); each command type grants what it needs here,
by DocType and right, so the list below is the whole of what automation may do.
"""

import frappe

from sarathi_erp_adapter import command_policy

ROLE = "Sarathi Automation"
# DocType -> rights, one line per command type that runs autonomously. Everything is a draft (command_policy), so no submit right.
GRANTS: dict[str, tuple[str, ...]] = {
	"Work Order": ("read", "write", "create"),  # workorder.propose
	"Purchase Order": ("read", "write", "create"),  # purchase_order.propose
	"Supplier": ("read",),  # ERPNext reads the supplier and the items when it fills a Purchase Order
	"Item": ("read",),
}


def apply() -> None:
	_user()
	_grants()


def _user() -> None:
	name = command_policy.service_user(frappe.local.site)
	if not frappe.db.exists("User", name):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": name,
				"first_name": "Sarathi Core",
				"user_type": "System User",
				"send_welcome_email": 0,
				"new_password": frappe.generate_hash(length=40),
				"enabled": 1,
				"roles": [{"role": ROLE}],
			}
		).insert(ignore_permissions=True)
		return
	user = frappe.get_doc("User", name)
	roles = {r.role for r in user.roles}
	if roles != {ROLE} or not user.enabled:
		user.roles = []
		user.append("roles", {"role": ROLE})
		user.enabled = 1
		user.save(ignore_permissions=True)


def _grants() -> None:
	from frappe.permissions import add_permission, update_permission_property

	for doctype, rights in GRANTS.items():
		if not frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": ROLE, "permlevel": 0}):
			add_permission(doctype, ROLE, 0)
		for right in ("read", "write", "create", "delete", "submit", "cancel", "amend"):
			update_permission_property(doctype, ROLE, 0, right, 1 if right in rights else 0)
