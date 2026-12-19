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
		allowlist = frappe.conf.get("sarathi_autonomous_commands") or []
		if not command_policy.autonomous_allowed(raw["command_type"], allowlist):
			raise command_rules.Rejected("not_allowed", "this command type is not on the tenant's allowlist")
		if claims["user"] != service_user():
			raise command_rules.Rejected("bad_actor", "autonomous commands are for the Core service user only")
		user = service_user()
		if not frappe.db.exists("User", {"name": user, "enabled": 1}):
			raise command_rules.Rejected("bad_actor", "the Core service user does not exist on this site")
	else:
		try:
			ref = core_tokens.verify_own(raw["user_request_ref"], _own_private_key(), frappe.local.site)
		except core_tokens.TokenError as exc:
			raise command_rules.Rejected("bad_user_reference", f"the user's request reference was refused ({exc.code})") from None
		user = ref["user"]  # from the adapter's own signature, not from Core's say-so
		if user != claims["user"]:
			raise command_rules.Rejected("bad_user_reference", "the reference names another user than the token")
		if not frappe.db.exists("User", {"name": user, "enabled": 1}):
			raise command_rules.Rejected("bad_user_reference", "unknown or disabled user")
	frappe.set_user(user)
	return user


def approver() -> str:
	named = frappe.conf.get("sarathi_approver")
	if named and frappe.db.exists("User", {"name": named, "enabled": 1}):
		return named
	rows = frappe.db.sql("""SELECT u.name FROM `tabUser` u JOIN `tabHas Role` r ON r.parent = u.name AND r.role = %s
		WHERE u.enabled = 1 AND u.name NOT IN ('Administrator', 'Guest') AND u.name NOT LIKE 'sarathi-core@%%' ORDER BY u.creation LIMIT 1""",
		(APPROVER_ROLE,))
	if not rows:
		raise command_rules.Rejected("no_approver", "no approver is set for this site (sarathi_approver) and none has the Manufacturing Manager role")
	return rows[0][0]


def finish_draft(doc, assignee: str) -> dict:
	"""The document stays a draft; a ToDo assigns it to the person who must approve it."""
	if doc.docstatus != 0 or not command_policy.covered(doc.doctype):
		raise command_rules.Rejected("not_a_draft", "a command may only leave covered documents as drafts")
	from frappe.desk.form.assign_to import add as assign

	assign({"assign_to": [assignee], "doctype": doc.doctype, "name": doc.name, "description": _("Proposed by Sarathi Core: please review and approve"),
	        "notify": 0})
	return {"document_type": doc.doctype, "document_name": doc.name}


def block_command_submit(doc, method=None):
	"""before_submit on every DocType: a command never submits a money, stock or tax document."""
	if frappe.flags.in_sarathi_command and command_policy.must_stay_draft(doc.doctype):
		frappe.throw(_("{0} created by Sarathi Core stays a draft until a person approves it.").format(doc.doctype), frappe.ValidationError)


def propose_work_order(raw: dict, claims: dict) -> dict:
	"""workorder.propose v1: a draft Work Order for the item and quantity, assigned to the approver."""
	p = raw["payload"]
	try:  # only the proposal's own fields are checked here; any other error is a real failure and must not look like a bad payload
		item_code, quantity = str(p["item_code"]), float(p["quantity"])
		if quantity <= 0:
			raise ValueError("quantity")
	except (KeyError, ValueError, TypeError):
		raise command_rules.Rejected("bad_payload", "the proposal needs an item_code and a positive quantity") from None
	frappe.flags.in_sarathi_command = True
	try:
		user = run_as(raw, claims)
		bom = p.get("bom") or frappe.db.get_value("BOM", {"item": item_code, "is_default": 1, "is_active": 1, "docstatus": 1})
		if not bom:
			raise command_rules.Rejected("no_bom", "the item has no default BOM and the proposal named none")
		wo = frappe.get_doc({"doctype": "Work Order", "production_item": item_code, "qty": quantity,
		                     "bom_no": bom, "fg_warehouse": p.get("warehouse"),
		                     "planned_start_date": p.get("planned_start"), "expected_delivery_date": p.get("planned_end"),
		                     "company": frappe.defaults.get_defaults().get("company") or frappe.db.get_single_value("Global Defaults", "default_company")})
		wo.flags.sarathi_actor = user
		wo.insert()  # permissions of the running user apply: a user who may not create Work Orders is refused here
		return finish_draft(wo, approver())
	finally:
		frappe.flags.in_sarathi_command = False
		frappe.set_user("Administrator")  # the endpoint is allow_guest: put the session back before the log is written


def install() -> None:
	from sarathi_erp_adapter import command_api

	command_api.register("workorder.propose", 1, propose_work_order)
