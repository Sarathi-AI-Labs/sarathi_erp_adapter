# SPDX-License-Identifier: GPL-3.0-only
"""What a command may and may not do (stories P4-11, P4-12, P4-13; architecture section 5.4). Pure: no Frappe.

* Autonomous commands run only if their type is on the tenant's allowlist (site config `sarathi_autonomous_commands`, a list; empty or
  missing means none). The allowlist is data the tenant's operator sets, never something a command carries.
* Money, stock and tax documents that a command creates stay drafts assigned to a person: a command may never submit, cancel or
  amend them (`MUST_STAY_DRAFT`). The list is by DocType name; unknown DocTypes are NOT in it, so a new command type that creates
  one must be reviewed against this list (the test below fails when a handler's output type is missing from both lists).
"""

MUST_STAY_DRAFT = frozenset(
	{
		"Sales Invoice",
		"Purchase Invoice",
		"Payment Entry",
		"Journal Entry",
		"Stock Entry",
		"Stock Reconciliation",
		"Delivery Note",
		"Purchase Receipt",
		"Credit Note",
		"Debit Note",
		"Expense Claim",
		"Payroll Entry",
		"Salary Slip",
		"Asset",
		"Asset Movement",
		"Landed Cost Voucher",
		"Period Closing Voucher",
		"Bank Transaction",
		"e-Invoice Log",
		"GST Return Log",
		"Purchase Order",
		"Sales Order",
	}
)
# documents a command may create that carry no money, stock or tax movement by themselves: still drafts, still assigned
DRAFT_ONLY_OK = frozenset({"Work Order", "Material Request"})


def autonomous_allowed(command_type: str, allowlist) -> bool:
	return isinstance(allowlist, (list, tuple, set, frozenset)) and command_type in set(allowlist)


def must_stay_draft(doctype: str) -> bool:
	return doctype in MUST_STAY_DRAFT or doctype in DRAFT_ONLY_OK


def covered(doctype: str) -> bool:
	"""Is this DocType known to the policy? A handler that creates an uncovered DocType must add it to one list first."""
	return doctype in MUST_STAY_DRAFT or doctype in DRAFT_ONLY_OK


def service_user(site: str) -> str:
	return f"sarathi-core@{site}"
