# SPDX-License-Identifier: GPL-3.0-only
"""Demand and stock for Core's replenishment forecast (story P5-07, architecture section 7.1).

A tenant-wide read behind Core's service token (`forecasting:read`, user `sarathi-core@<site>`); a person's token never opens it.
Rows come in pages of at most `limit` (500 by default, 5000 at most): a page is a whole number of ITEMS, keyset on the item code, so
the ERP is never held by one long query and Core never holds raw history. Per item:

* one `stock` row: on hand and on order summed over every warehouse (negative stock reads as none), the item's default supplier and
  warehouse and its lead time in days;
* one `demand` row per week with outflows: the Monday of the week and the units delivered to customers (Delivery Note stock ledger
  entries). Transfers, issues, returns and cancelled entries are not demand.
"""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe.utils import getdate, nowdate

from sarathi_erp_adapter import core_auth, totals

DEMAND_VOUCHERS = ("Delivery Note",)
DEFAULT_HISTORY_WEEKS = 26
MAX_HISTORY_WEEKS = 104
MAX_ROWS = 5000


def items_per_page(limit: int, history_weeks: int) -> int:
	"""How many items fit in `limit` rows: each has one stock row and at most `history_weeks + 1` weeks of demand (the running week too)."""
	return max(1, limit // (history_weeks + 2))


def decimal_string(value) -> str:
	"""Contract Decimal: no exponent, at most 6 decimals; negative or missing reads as zero."""
	number = Decimal(str(value if value not in (None, "") else 0))
	if number < 0:
		return "0"
	return format(number.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP).normalize(), "f")


def _guard():
	core_auth.require_service(core_auth.bearer(), "forecasting:read")


@frappe.whitelist(allow_guest=True, methods=["POST"])
def demand_page(
	cursor: str | None = None, limit: int = 500, history_weeks: int = DEFAULT_HISTORY_WEEKS
) -> dict:
	_guard()
	return page(cursor, limit, history_weeks)


def page(cursor: str | None, limit, history_weeks) -> dict:
	limit = totals.clamp_limit(limit, 500, MAX_ROWS)
	if (
		isinstance(history_weeks, bool)
		or not isinstance(history_weeks, int)
		or not 8 <= history_weeks <= MAX_HISTORY_WEEKS
	):
		frappe.throw(f"history_weeks must be 8 to {MAX_HISTORY_WEEKS}", frappe.ValidationError)
	count = items_per_page(limit, history_weeks)
	today = getdate(nowdate())
	since = today - timedelta(days=today.weekday() + 7 * history_weeks)
	vouchers = list(DEMAND_VOUCHERS)
	items = frappe.db.sql_list(
		"""SELECT DISTINCT item_code FROM `tabStock Ledger Entry` WHERE is_cancelled = 0 AND actual_qty < 0 AND voucher_type IN %(v)s
		AND posting_date >= %(since)s AND item_code > %(after)s ORDER BY item_code LIMIT %(n)s""",
		{"v": vouchers, "since": since, "after": cursor or "", "n": count},
	)
	if not items:
		return {"rows": [], "next": None}
	disabled = set(frappe.get_all("Item", filters={"name": ["in", items], "disabled": 1}, pluck="name"))
	live = [i for i in items if i not in disabled]
	rows = _stock_rows(live) if live else []
	weekly = (
		frappe.db.sql(
			"""SELECT item_code, DATE_SUB(posting_date, INTERVAL WEEKDAY(posting_date) DAY) AS week_start, SUM(-actual_qty) AS quantity
		FROM `tabStock Ledger Entry` WHERE is_cancelled = 0 AND actual_qty < 0 AND voucher_type IN %(v)s AND posting_date >= %(since)s
		AND item_code IN %(items)s GROUP BY item_code, week_start ORDER BY item_code, week_start""",
			{"v": vouchers, "since": since, "items": live or [""]},
			as_dict=True,
		)
		if live
		else []
	)
	by_item: dict[str, list] = {}
	for w in weekly:
		by_item.setdefault(w.item_code, []).append(
			{
				"kind": "demand",
				"item_code": w.item_code,
				"week_start": str(w.week_start),
				"quantity": decimal_string(w.quantity),
			}
		)
	out = []
	for stock in rows:
		out.append(stock)
		out.extend(by_item.get(stock["item_code"], []))
	return {"rows": out, "next": items[-1] if len(items) == count else None}


def _stock_rows(items: list[str]) -> list[dict]:
	bins = {
		b.item_code: b
		for b in frappe.db.sql(
			"""SELECT item_code, SUM(actual_qty) AS on_hand, SUM(ordered_qty) AS on_order FROM `tabBin` WHERE item_code IN %(i)s GROUP BY item_code""",
			{"i": items},
			as_dict=True,
		)
	}
	defaults: dict[str, dict] = {}
	for d in frappe.get_all(
		"Item Default",
		filters={"parent": ["in", items], "parenttype": "Item"},
		fields=["parent", "default_supplier", "default_warehouse"],
		order_by="idx desc",
	):
		defaults[d.parent] = d  # the first row (lowest idx) wins: it is applied last
	lead = {
		i.name: i.lead_time_days
		for i in frappe.get_all("Item", filters={"name": ["in", items]}, fields=["name", "lead_time_days"])
	}
	minimum = {
		i.name: i.min_order_qty
		for i in frappe.get_all("Item", filters={"name": ["in", items]}, fields=["name", "min_order_qty"])
	}
	rows = []
	for code in items:
		b, d = bins.get(code), defaults.get(code)
		row = {
			"kind": "stock",
			"item_code": code,
			"on_hand": decimal_string(b.on_hand if b else 0),
			"on_order": decimal_string(b.on_order if b else 0),
		}
		if d and d.default_supplier:
			row["supplier"] = d.default_supplier
		if d and d.default_warehouse:
			row["warehouse"] = d.default_warehouse
		if lead.get(code):
			row["lead_time_days"] = int(lead[code])
		if minimum.get(code) and minimum[code] > 0:
			row["min_order_qty"] = decimal_string(
				minimum[code]
			)  # the item's own minimum order: Core never proposes less
		rows.append(row)
	return rows
