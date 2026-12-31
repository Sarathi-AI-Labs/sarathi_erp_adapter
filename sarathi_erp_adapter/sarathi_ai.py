# SPDX-License-Identifier: GPL-3.0-only
"""The Sarathi AI icon and its Reorder screen (story P8-25). The Ask screen's server side is `assistant.py`.

* The icon is on the home page only where Sarathi Core is connected, and only for people who may use the Assistant.
* `reorder_suggestions` asks Core what to order now. The numbers cover the whole company, so it needs the tenant-wide capability: a
  person limited to some companies or territories does not get it. Core only calculates; it changes nothing here.
* `make_draft_order` makes one draft Purchase Order AS THE LOGGED-IN PERSON, with their own permissions, when they press the button.
  It is never submitted here: a person opens it, checks the price and approves it.

Errors shown to people never carry Core's address, a token or Core's own messages.
"""

import frappe
import requests
from frappe import _

from sarathi_erp_adapter import capabilities, command_modes, command_rules, core_auth

TIMEOUT_SECONDS = 25
COUNTS = ("horizon_weeks", "items", "enough_stock", "too_little_history", "not_shown")
ROW_FIELDS = ("item_code", "quantity", "expected_demand", "on_hand", "on_order", "supplier", "required_by")
MESSAGES = {
	413: "There is too much sales history to calculate on this screen.",
	429: "Somebody else is calculating right now. Try again in a moment.",
	504: "The calculation took too long. Try again later.",
}


def _core_url() -> str:
	return (frappe.db.get_single_value(core_auth.SETTINGS, "core_url") or "").rstrip("/")


def _caps() -> list[str]:
	user = frappe.session.user
	return [] if user == "Guest" else capabilities.derive(frappe.get_roles(user), core_auth._restricted(user))


def _may_see_reorder(caps) -> bool:
	return {"forecasting:read", capabilities.TENANT_WIDE} <= set(caps) and bool(
		frappe.has_permission("Item", "read")
	)


def has_app_permission() -> bool:
	"""Whether the home page shows the Sarathi AI icon to this person."""
	return bool(_core_url()) and "agents:read" in _caps()


@frappe.whitelist()
def screens() -> dict:
	caps = _caps()
	connected = bool(_core_url())
	return {
		"connected": connected,
		"ask": connected and "agents:read" in caps,
		"reorder": connected and _may_see_reorder(caps),
	}


@frappe.whitelist()
def reorder_suggestions() -> dict:
	caps = _caps()
	if not _may_see_reorder(caps):
		frappe.throw(_("You may not see reorder suggestions."), frappe.PermissionError)
	url = _core_url()
	if not url:
		frappe.throw(_("Sarathi Core is not connected on this site."), frappe.ValidationError)
	token = core_auth._sign(frappe.session.user, caps)
	try:
		reply = requests.get(
			f"{url}/forecasting/replenishment/suggestions",
			headers={"Authorization": f"Bearer {token}"},
			timeout=TIMEOUT_SECONDS,
		)
		body = reply.json() if reply.status_code == 200 else None
	except (requests.RequestException, ValueError):
		frappe.throw(_("Sarathi AI could not be reached. Try again in a moment."), frappe.ValidationError)
	if reply.status_code != 200:
		frappe.throw(
			_(MESSAGES.get(reply.status_code, "Sarathi AI could not calculate the suggestions.")),
			frappe.ValidationError,
		)
	if not isinstance(body, dict) or not isinstance(body.get("suggestions"), list):
		frappe.throw(_("Sarathi AI sent an answer this page cannot read."), frappe.ValidationError)
	rows = [{key: row.get(key) for key in ROW_FIELDS} for row in body["suggestions"] if isinstance(row, dict)]
	return {
		**{key: body.get(key) for key in COUNTS},
		"suggestions": _add_names_and_drafts(rows),
		"can_order": bool(frappe.has_permission("Purchase Order", "create")),
	}


def _add_names_and_drafts(rows: list[dict]) -> list[dict]:
	"""The item's name and unit, and a draft order that is already waiting. Items this person may not open are left out."""
	codes = [row["item_code"] for row in rows]
	if not codes:
		return []
	items = {
		i.name: i
		for i in frappe.get_list(
			"Item",
			filters={"name": ["in", codes]},
			fields=["name", "item_name", "stock_uom"],
			limit_page_length=len(codes),
		)
	}
	drafts = _drafts(codes)
	return [
		{
			**row,
			"item_name": items[row["item_code"]].item_name,
			"unit": items[row["item_code"]].stock_uom,
			"draft": drafts.get(row["item_code"]),
		}
		for row in rows
		if row["item_code"] in items
	]


def _drafts(codes: list[str]) -> dict[str, str]:
	"""item -> its newest draft Purchase Order, among those this person may open."""
	if not frappe.has_permission("Purchase Order", "read"):
		return {}
	lines = frappe.get_all(
		"Purchase Order Item",
		filters={"item_code": ["in", codes], "docstatus": 0, "parenttype": "Purchase Order"},
		fields=["item_code", "parent"],
		order_by="creation asc",
	)
	if not lines:
		return {}
	names = list({line.parent for line in lines})
	readable = set(
		frappe.get_list(
			"Purchase Order",
			filters={"name": ["in", names]},
			pluck="name",
			limit_page_length=len(names),
		)
	)
	return {line.item_code: line.parent for line in lines if line.parent in readable}


@frappe.whitelist(methods=["POST"])
def make_draft_order(
	item_code: str, quantity: float, required_by: str | None = None, supplier: str | None = None
) -> dict:
	"""One draft Purchase Order in the item's stock unit, made as the logged-in person. A waiting draft is returned, not made twice."""
	frappe.has_permission("Purchase Order", "create", throw=True)
	frappe.has_permission("Item", "read", item_code, throw=True)
	quantity = frappe.utils.flt(quantity)
	if not 0 < quantity < 1e12:
		frappe.throw(_("Enter a quantity above zero."), frappe.ValidationError)
	if waiting := _drafts([item_code]).get(item_code):
		return {"name": waiting, "existing": True}
	try:
		supplier = command_modes._supplier_for(item_code, supplier)
	except command_rules.Rejected:
		frappe.throw(_("Choose a supplier for this item."), frappe.ValidationError)
	required_by = max(frappe.utils.getdate(required_by), frappe.utils.getdate())
	order = frappe.get_doc(
		{
			"doctype": "Purchase Order",
			"supplier": supplier,
			"company": frappe.defaults.get_user_default("Company")
			or frappe.db.get_single_value("Global Defaults", "default_company"),
			"transaction_date": frappe.utils.nowdate(),
			"schedule_date": required_by,
			"items": [command_modes.order_line(item_code, quantity, required_by)],
		}
	)
	order.insert()
	order.add_comment("Comment", _("Made from a Sarathi AI reorder suggestion."))
	return {"name": order.name, "existing": False}
