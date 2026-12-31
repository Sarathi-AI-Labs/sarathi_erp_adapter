# SPDX-License-Identifier: GPL-3.0-only
"""The two ways a command runs (stories P4-11, P4-12, P4-13; architecture section 5.4), and the first command, `workorder.propose`.

* **user_initiated** runs as the user, only after the adapter verifies the user's own signed request reference (a token this adapter
  signed for them) and that it names the same user as Core's token. The session user is set to the user in that VERIFIED reference,
  never to a name Core supplied. Frappe's own permission checks then apply to the document.
* **autonomous** runs as `sarathi-core@<site>` (role "Sarathi Automation", no desk access), and only for command types on the tenant's
  allowlist. The user name is derived from the site, never from the command.
* **Drafts.** Whatever a command creates stays a draft (docstatus 0) and is assigned to the approver (site config `sarathi_approver`,
  else the first enabled user with the Manufacturing Manager role). While a command runs, submitting a money, stock or tax document
  is refused (`block_command_submit`, a `before_submit` hook).
"""

import frappe
from frappe import _

from sarathi_erp_adapter import command_policy, command_rules, core_auth, core_tokens

APPROVER_ROLE = "Manufacturing Manager"
PURCHASE_APPROVER_ROLE = "Purchase Manager"


def site_setting(key, default=None):
	"""A site setting read from the files NOW. `frappe.conf` is cached per process for 60 seconds, so a removed allowlist entry or a changed
	approver would keep working for up to a minute; these two are security controls and must apply on the next command."""
	return frappe.get_site_config().get(key, default)


def service_user() -> str:
	return command_policy.service_user(frappe.local.site)


def _own_private_key() -> str:
	doc = frappe.get_single(core_auth.SETTINGS)
	key = doc.get_password("adapter_private_key", raise_exception=False)
	if not key:
		raise command_rules.Rejected("not_connected", "this site has no Core keys")
	return key


def run_as(raw: dict, claims: dict):
	"""The user a command runs as, verified: returns the user name and switches the session to it."""
	if raw["mode"] == "autonomous":
		allowlist = site_setting("sarathi_autonomous_commands") or []
		if not command_policy.autonomous_allowed(raw["command_type"], allowlist):
			raise command_rules.Rejected("not_allowed", "this command type is not on the tenant's allowlist")
		if claims["user"] != service_user():
			raise command_rules.Rejected(
				"bad_actor", "autonomous commands are for the Core service user only"
			)
		user = service_user()
		if not frappe.db.exists("User", {"name": user, "enabled": 1}):
			raise command_rules.Rejected("bad_actor", "the Core service user does not exist on this site")
	else:
		try:
			ref = core_tokens.verify_own(raw["user_request_ref"], _own_private_key(), frappe.local.site)
		except core_tokens.TokenError as exc:
			raise command_rules.Rejected(
				"bad_user_reference", f"the user's request reference was refused ({exc.code})"
			) from None
		user = ref["user"]  # from the adapter's own signature, not from Core's say-so
		if user != claims["user"]:
			raise command_rules.Rejected(
				"bad_user_reference", "the reference names another user than the token"
			)
		if not frappe.db.exists("User", {"name": user, "enabled": 1}):
			raise command_rules.Rejected("bad_user_reference", "unknown or disabled user")
	frappe.set_user(user)
	return user


def approver(role: str = APPROVER_ROLE) -> str:
	named = site_setting("sarathi_approver")
	if named and frappe.db.exists("User", {"name": named, "enabled": 1}):
		return named
	rows = frappe.db.sql(
		"""SELECT u.name FROM `tabUser` u JOIN `tabHas Role` r ON r.parent = u.name AND r.role = %s
		WHERE u.enabled = 1 AND u.name NOT IN ('Administrator', 'Guest') AND u.name NOT LIKE 'sarathi-core@%%' ORDER BY u.creation LIMIT 1""",
		(role,),
	)
	if not rows:
		raise command_rules.Rejected(
			"no_approver", f"no approver is set for this site (sarathi_approver) and none has the {role} role"
		)
	return rows[0][0]


def finish_draft(doc, assignee: str) -> dict:
	"""The document stays a draft; a ToDo assigns it to the person who must approve it."""
	if doc.docstatus != 0 or not command_policy.covered(doc.doctype):
		raise command_rules.Rejected("not_a_draft", "a command may only leave covered documents as drafts")
	from frappe.desk.form.assign_to import add as assign

	assign(
		{
			"assign_to": [assignee],
			"doctype": doc.doctype,
			"name": doc.name,
			"description": _("Proposed by Sarathi Core: please review and approve"),
			"notify": 0,
		}
	)
	return {"document_type": doc.doctype, "document_name": doc.name}


def block_command_submit(doc, method=None):
	"""before_submit on every DocType: a command never submits a money, stock or tax document."""
	if frappe.flags.in_sarathi_command and command_policy.must_stay_draft(doc.doctype):
		frappe.throw(
			_("{0} created by Sarathi Core stays a draft until a person approves it.").format(doc.doctype),
			frappe.ValidationError,
		)


def propose_work_order(raw: dict, claims: dict) -> dict:
	"""workorder.propose v1: a draft Work Order for the item and quantity, assigned to the approver."""
	p = raw["payload"]
	try:  # only the proposal's own fields are checked here; any other error is a real failure and must not look like a bad payload
		item_code, quantity = str(p["item_code"]), float(p["quantity"])
		if quantity <= 0:
			raise ValueError("quantity")
	except (KeyError, ValueError, TypeError):
		raise command_rules.Rejected(
			"bad_payload", "the proposal needs an item_code and a positive quantity"
		) from None
	frappe.flags.in_sarathi_command = True
	try:
		user = run_as(raw, claims)
		bom = p.get("bom") or frappe.db.get_value(
			"BOM", {"item": item_code, "is_default": 1, "is_active": 1, "docstatus": 1}
		)
		if not bom:
			raise command_rules.Rejected("no_bom", "the item has no default BOM and the proposal named none")
		wo = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": item_code,
				"qty": quantity,
				"bom_no": bom,
				"fg_warehouse": p.get("warehouse"),
				"planned_start_date": p.get("planned_start"),
				"expected_delivery_date": p.get("planned_end"),
				"company": frappe.defaults.get_defaults().get("company")
				or frappe.db.get_single_value("Global Defaults", "default_company"),
			}
		)
		wo.flags.sarathi_actor = user
		wo.sarathi_created_by_core, wo.sarathi_command_id = 1, command_rules.command_id(raw)
		wo.insert()  # permissions of the running user apply: a user who may not create Work Orders is refused here
		return finish_draft(wo, approver())
	finally:
		frappe.flags.in_sarathi_command = False
		frappe.set_user(
			"Administrator"
		)  # the endpoint is allow_guest: put the session back before the log is written


def _supplier_for(item_code: str, named: str | None) -> str:
	if named:
		if not frappe.db.exists("Supplier", {"name": named, "disabled": 0}):
			raise command_rules.Rejected(
				"no_supplier",
				"the proposal names a supplier this site does not have, or one that is disabled",
			)
		return named
	row = frappe.db.sql(
		"""SELECT default_supplier FROM `tabItem Default` WHERE parent = %s AND parenttype = 'Item'
		AND IFNULL(default_supplier, '') != '' ORDER BY idx LIMIT 1""",
		(item_code,),
	)
	if not row:
		raise command_rules.Rejected(
			"no_supplier", "the proposal names no supplier and the item has no default supplier"
		)
	return row[0][0]


def order_line(item_code: str, quantity: float, required_by) -> dict:
	"""A Purchase Order line in the item's STOCK unit. Suggested quantities are in that unit; without naming it ERPNext takes the item's
	purchase unit, and 400 pieces would become 400 boxes."""
	return {
		"item_code": item_code,
		"qty": quantity,
		"schedule_date": required_by,
		"uom": frappe.db.get_value("Item", item_code, "stock_uom"),
		"conversion_factor": 1,
	}


def propose_purchase_order(raw: dict, claims: dict) -> dict:
	"""purchase_order.propose v1: a draft Purchase Order for the item and quantity, assigned to the approver (a Purchase Manager)."""
	p = raw["payload"]
	try:  # only the proposal's own fields are checked here; any other error is a real failure and must not look like a bad payload
		item_code, quantity = str(p["item_code"]).strip(), float(p["quantity"])
		required_by = frappe.utils.getdate(p["required_by"])
		if not item_code or quantity <= 0 or quantity != quantity or quantity == float("inf"):
			raise ValueError("proposal")
	except (KeyError, ValueError, TypeError, frappe.ValidationError):
		raise command_rules.Rejected(
			"bad_payload", "the proposal needs an item_code, a positive quantity and a required_by date"
		) from None
	frappe.flags.in_sarathi_command = True
	try:
		user = run_as(raw, claims)
		if not frappe.db.exists("Item", {"name": item_code, "disabled": 0}):
			raise command_rules.Rejected("no_item", "the item does not exist or is disabled")
		supplier = _supplier_for(item_code, p.get("supplier"))
		warehouse = (
			p.get("warehouse")
			if p.get("warehouse") and frappe.db.exists("Warehouse", p.get("warehouse"))
			else None
		)
		line = order_line(item_code, quantity, required_by)
		if warehouse:
			line["warehouse"] = warehouse
		po = frappe.get_doc(
			{
				"doctype": "Purchase Order",
				"supplier": supplier,
				"schedule_date": required_by,
				"transaction_date": frappe.utils.nowdate(),
				"company": frappe.defaults.get_defaults().get("company")
				or frappe.db.get_single_value("Global Defaults", "default_company"),
				"items": [line],
			}
		)
		po.flags.sarathi_actor = user
		po.sarathi_created_by_core, po.sarathi_command_id = 1, command_rules.command_id(raw)
		po.insert()  # permissions of the running user apply: the automation role may create, never submit
		return finish_draft(po, approver(PURCHASE_APPROVER_ROLE))
	finally:
		frappe.flags.in_sarathi_command = False
		frappe.set_user(
			"Administrator"
		)  # the endpoint is allow_guest: put the session back before the log is written


def install() -> None:
	from sarathi_erp_adapter import command_api

	command_api.register("workorder.propose", 1, propose_work_order)
	command_api.register("purchase_order.propose", 1, propose_purchase_order)
