# SPDX-License-Identifier: GPL-3.0-only
"""The five team pages with their numbers and charts (story P10-05).

They are Frappe's own pages, number cards and charts, so every figure is read with the access of the person who looks. `apply()` runs on
every fresh site and every migrate, after the teams' rules. A figure needs its record type and its team: on a site without Frappe HR
or without manufacturing it is left out, and the page of a team the site does not have is hidden.
"""

import json
from dataclasses import dataclass, field

import frappe
from frappe.desk.doctype.dashboard_chart import dashboard_chart
from frappe.query_builder.functions import Sum
from frappe.utils import flt, get_datetime, now_datetime
from frappe.utils.data import format_date
from frappe.utils.dateutils import get_from_date_from_timespan, get_period, get_period_beginning

from sarathi_erp_adapter import modules_state, teams
from sarathi_erp_adapter.dashboard_lock import product_change

MODULE = "Sarathi ERP Adapter"
ORANGE, CYAN, NAVY = "#F87103", "#07B6D5", "#0B2231"
TIME_GRAINS = ("Daily", "Weekly", "Monthly", "Quarterly", "Yearly")
TODAY = "frappe.datetime.get_today()"  # the browser puts today's date in its place
HERE = "sarathi_erp_adapter.team_dashboards."


@dataclass(frozen=True)
class Card:
	label: str
	team: str  # whose figure it is; the owner's page also shows other teams' cards
	doctype: str
	filters: tuple = ()  # (field, operator, value)
	today: tuple = ()  # (field, operator), compared with today
	add_up: str = ""  # empty: count
	method: str = ""


@dataclass(frozen=True)
class Chart:
	label: str
	team: str
	doctype: str
	kind: str  # Count, Sum or Group By
	filters: tuple = ()
	today: tuple = ()
	add_up: str = ""
	date: str = ""
	every: str = ""  # Weekly or Monthly
	group: str = ""


@dataclass(frozen=True)
class Page:
	icon: str
	cards: tuple[str, ...]
	charts: tuple[str, ...]
	links: tuple[str, ...] = field(default=())


ON = ("docstatus", "=", 1)
RUNNING_ORDERS = (ON, ("status", "not in", ["Completed", "Stopped", "Closed", "Cancelled"]))

CARDS: dict[str, Card] = {
	"sales_month": Card(
		"Sales This Month",
		"owner",
		"Sales Invoice",
		(ON, ("posting_date", "Timespan", "this month")),
		add_up="base_net_total",
	),
	"to_collect": Card(
		"Money to Collect",
		"owner",
		"Sales Invoice",
		(ON, ("outstanding_amount", ">", 0)),
		add_up="outstanding_amount",
	),
	"to_pay": Card(
		"Money to Pay",
		"owner",
		"Purchase Invoice",
		(ON, ("outstanding_amount", ">", 0)),
		add_up="outstanding_amount",
	),
	"stock_value": Card("Stock Value", "stock", "Bin", add_up="stock_value"),
	"orders_open": Card("Open Work Orders", "production", "Work Order", RUNNING_ORDERS),
	"orders_late": Card(
		"Late Work Orders", "production", "Work Order", RUNNING_ORDERS, (("planned_end_date", "<"),)
	),
	"orders_today": Card(
		"Work Orders Due Today",
		"production",
		"Work Order",
		(*RUNNING_ORDERS, ("planned_end_date", "Timespan", "today")),
	),
	"orders_finished": Card(
		"Finished This Week",
		"production",
		"Work Order",
		(ON, ("status", "=", "Completed"), ("actual_end_date", "Timespan", "this week")),
	),
	"orders_short": Card("Short of Material", "production", "Work Order", method="short_of_material"),
	"below_reorder": Card("Items Below Reorder Level", "stock", "Bin", method="below_reorder"),
	"to_receive": Card(
		"Receipts Pending",
		"stock",
		"Purchase Order",
		(ON, ("status", "in", ["To Receive", "To Receive and Bill"])),
	),
	"to_deliver": Card(
		"Deliveries Pending",
		"stock",
		"Sales Order",
		(ON, ("status", "in", ["To Deliver", "To Deliver and Bill"])),
	),
	"staff": Card("Active Staff", "hr", "Employee", (("status", "=", "Active"),)),
	"on_leave": Card(
		"On Leave Today",
		"hr",
		"Leave Application",
		(ON, ("status", "=", "Approved")),
		(("from_date", "<="), ("to_date", ">=")),
	),
	"leave_open": Card(
		"Leave to Approve", "hr", "Leave Application", (("docstatus", "=", 0), ("status", "=", "Open"))
	),
	"jobs": Card("Open Jobs", "hr", "Job Opening", (("status", "=", "Open"),)),
	"leads_new": Card("New Leads This Month", "marketing", "Lead", (("creation", "Timespan", "this month"),)),
	"leads_qualified": Card(
		"Qualified Leads", "marketing", "Lead", (("qualification_status", "=", "Qualified"),)
	),
	"leads_converted": Card("Converted Leads", "marketing", "Lead", (("status", "=", "Converted"),)),
	"campaigns": Card("Running Campaigns", "marketing", "Email Campaign", (("status", "=", "In Progress"),)),
	# With the Sales CRM app the leads are its own records, not ERPNext's.
	"crm_leads_new": Card(
		"New Leads This Month (CRM)",
		"marketing",
		"CRM Lead",
		(("creation", "Timespan", "this month"),),
		method="crm_leads_new",
	),
	"crm_leads_qualified": Card(
		"Qualified Leads (CRM)",
		"marketing",
		"CRM Lead",
		(("status", "=", "Qualified"),),
		method="crm_leads_qualified",
	),
	"crm_leads_converted": Card(
		"Converted Leads (CRM)",
		"marketing",
		"CRM Lead",
		(("converted", "=", 1),),
		method="crm_leads_converted",
	),
}

CHARTS: dict[str, Chart] = {
	"sales_by_month": Chart(
		"Sales by Month",
		"owner",
		"Sales Invoice",
		"Sum",
		(ON,),
		add_up="base_net_total",
		date="posting_date",
		every="Monthly",
	),
	"overdue": Chart(
		"Overdue Payments by Customer",
		"owner",
		"Sales Invoice",
		"Group By",
		(ON, ("outstanding_amount", ">", 0)),
		(("due_date", "<"),),
		add_up="outstanding_amount",
		group="customer",
	),
	"sales_orders": Chart(
		"Sales Orders by Status", "owner", "Sales Order", "Group By", (ON,), group="status"
	),
	"output": Chart(
		"Output by Week",
		"production",
		"Work Order",
		"Sum",
		(ON,),
		add_up="produced_qty",
		date="actual_end_date",
		every="Weekly",
	),
	"work_orders": Chart(
		"Work Orders by Status", "production", "Work Order", "Group By", (ON,), group="status"
	),
	"value_by_warehouse": Chart(
		"Stock Value by Warehouse",
		"stock",
		"Bin",
		"Group By",
		(("stock_value", ">", 0),),
		add_up="stock_value",
		group="warehouse",
	),
	"movement": Chart(
		"Stock Movements by Week",
		"stock",
		"Stock Ledger Entry",
		"Count",
		(("is_cancelled", "=", 0),),
		date="posting_date",
		every="Weekly",
	),
	"joiners": Chart("Joiners by Month", "hr", "Employee", "Count", date="date_of_joining", every="Monthly"),
	"leavers": Chart("Leavers by Month", "hr", "Employee", "Count", date="relieving_date", every="Monthly"),
	"attendance": Chart(
		"Attendance by Week",
		"hr",
		"Attendance",
		"Count",
		(ON, ("status", "in", ["Present", "Work From Home", "Half Day"])),
		date="attendance_date",
		every="Weekly",
	),
	"leads_by_source": Chart("Leads by Source", "marketing", "Lead", "Group By", group="utm_source"),
	"leads_by_month": Chart("Leads by Month", "marketing", "Lead", "Count", date="creation", every="Monthly"),
	"crm_leads_by_source": Chart(
		"Leads by Source (CRM)", "marketing", "CRM Lead", "Group By", group="source"
	),
	"crm_leads_by_month": Chart(
		"Leads by Month (CRM)", "marketing", "CRM Lead", "Count", date="creation", every="Monthly"
	),
}

PAGES: dict[str, Page] = {
	"owner": Page(
		"chart-column",
		("sales_month", "to_collect", "to_pay", "stock_value", "orders_open", "on_leave"),
		("sales_by_month", "overdue", "sales_orders"),
		("Sales Invoice", "Purchase Invoice", "Sales Order"),
	),
	"production": Page(
		"factory",
		("orders_open", "orders_late", "orders_today", "orders_finished", "orders_short"),
		("output", "work_orders"),
		("Work Order", "Production Plan", "Job Card"),
	),
	"stock": Page(
		"package",
		("below_reorder", "to_receive", "to_deliver", "stock_value"),
		("value_by_warehouse", "movement"),
		("Stock Entry", "Purchase Receipt", "Delivery Note"),
	),
	"hr": Page(
		"users",
		("staff", "on_leave", "leave_open", "jobs"),
		("joiners", "leavers", "attendance"),
		("Employee", "Leave Application", "Attendance"),
	),
	"marketing": Page(
		"megaphone",
		("leads_new", "leads_qualified", "leads_converted", "campaigns"),
		("leads_by_source", "leads_by_month"),
		("Lead", "Campaign", "Email Campaign"),
	),
}


def record_name(label: str) -> str:
	return f"Sarathi {label}"


def _here(item) -> bool:
	return item.team in teams.available() and bool(frappe.db.exists("DocType", item.doctype))


def figures_of(key: str) -> tuple[list[str], list[str]]:
	"""The numbers and charts of a team's page on this site."""
	crm = bool(frappe.db.exists("DocType", "CRM Lead"))

	def chosen(names, table):
		swapped = [f"crm_{n}" if crm and f"crm_{n}" in table else n for n in names]
		return [n for n in swapped if _here(table[n])]

	return chosen(PAGES[key].cards, CARDS), chosen(PAGES[key].charts, CHARTS)


def _filters(item) -> dict:
	return {
		"filters_json": json.dumps([[item.doctype, *f] for f in item.filters]),
		"dynamic_filters_json": json.dumps([[item.doctype, *f, TODAY] for f in item.today]),
	}


def _card(card: Card) -> dict:
	values = {
		"label": card.label,
		"is_public": 1,
		"module": MODULE,
		"document_type": card.doctype,
		"color": NAVY,
	}
	if card.method:
		# no currency: Frappe fills in the site's own on a new card, and then writes a count as money
		return {
			**values,
			"type": "Custom",
			"method": HERE + card.method,
			"filters_json": "[]",
			"currency": "",
		}
	return {
		**values,
		"type": "Document Type",
		"function": "Sum" if card.add_up else "Count",
		"aggregate_function_based_on": card.add_up or None,
		**_filters(card),
	}


def _chart(chart: Chart) -> dict:
	values = {
		"is_public": 1,
		"module": MODULE,
		"document_type": chart.doctype,
		"chart_type": chart.kind,
		"type": "Bar",
		"color": ORANGE if chart.kind == "Group By" else CYAN,
		**_filters(chart),
	}
	if chart.kind == "Group By":
		return {
			**values,
			"group_by_based_on": chart.group,
			"group_by_type": "Sum" if chart.add_up else "Count",
			"aggregate_function_based_on": chart.add_up or None,
			"number_of_groups": 10,
		}
	return {
		**values,
		"timeseries": 1,
		"based_on": chart.date,
		"value_based_on": chart.add_up or None,
		"timespan": "Last Year" if chart.every == "Monthly" else "Last Quarter",
		"time_interval": chart.every,
	}


def _page(key: str) -> dict:
	page, name = PAGES[key], record_name(teams.TEAMS[key].label)
	cards, charts = figures_of(key)
	links = [d for d in page.links if frappe.db.exists("DocType", d)]
	blocks = [
		*(("shortcut", {"shortcut_name": d, "col": 4}) for d in links),
		*(("number_card", {"number_card_name": CARDS[c].label, "col": 4}) for c in cards),
		*(("chart", {"chart_name": CHARTS[c].label, "col": 6 if len(charts) > 1 else 12}) for c in charts),
	]
	return {
		"title": name,
		"module": MODULE,
		"type": "Workspace",
		"icon": page.icon,
		"public": 1,
		"is_hidden": int(key not in teams.available()),
		"content": json.dumps(
			[{"id": f"{key}{n}", "type": kind, "data": data} for n, (kind, data) in enumerate(blocks)]
		),
		"shortcuts": [{"type": "DocType", "link_to": d, "label": d, "doc_view": "List"} for d in links],
		"number_cards": [
			{"number_card_name": record_name(CARDS[c].label), "label": CARDS[c].label} for c in cards
		],
		"charts": [{"chart_name": record_name(CHARTS[c].label), "label": CHARTS[c].label} for c in charts],
		"roles": [{"role": teams.TEAMS[key].view_role}],
	}


def _put(doctype: str, name: str, values: dict, key: str) -> None:
	"""Create the record, or bring it back to `values`. A correct one is not saved, so nothing looks changed."""
	new = not frappe.db.exists(doctype, name)
	doc = frappe.new_doc(doctype) if new else frappe.get_doc(doctype, name)
	if new:
		doc.set(key, name)
	different = new
	for fieldname, value in values.items():
		if isinstance(value, list):
			now = [
				{k: row.get(k) for k in wanted}
				for row, wanted in zip(doc.get(fieldname), value, strict=False)
			]
			if len(doc.get(fieldname)) != len(value) or now != value:
				doc.set(fieldname, value)
				different = True
		elif (doc.get(fieldname) or None) != (value or None):
			doc.set(fieldname, value)
			different = True
	if different:
		doc.flags.ignore_permissions = True
		doc.insert(set_name=name) if new else doc.save()


def apply() -> None:
	"""The cards, charts and pages of the teams. Idempotent."""
	with product_change():
		for card in CARDS.values():
			if _here(card):
				_put("Number Card", record_name(card.label), _card(card), "name")
		for chart in CHARTS.values():
			if _here(chart):
				_put("Dashboard Chart", record_name(chart.label), _chart(chart), "chart_name")
		for key, team in teams.TEAMS.items():
			name = record_name(team.label)
			if key in teams.available():
				_put("Workspace", name, _page(key), "label")
			elif frappe.db.get_value("Workspace", name, "is_hidden") == 0:
				frappe.db.set_value("Workspace", name, "is_hidden", 1)


# Numbers that one filter cannot give
# -----------------------------------


@frappe.whitelist()
def below_reorder(filters=None) -> dict:
	"""Items with less stock than their reorder level, in the warehouses the caller may see."""
	bins = frappe.get_list("Bin", fields=["item_code", "warehouse", "projected_qty"], limit=0)
	stock = {(row.item_code, row.warehouse): flt(row.projected_qty) for row in bins}
	levels = frappe.get_all(
		"Item Reorder",
		filters={"parenttype": "Item", "warehouse_reorder_level": (">", 0)},
		fields=["parent", "warehouse", "warehouse_reorder_level"],
		limit=0,
	)
	allowed = set(frappe.get_list("Warehouse", pluck="name", limit=0))
	items = {
		row.parent
		for row in levels
		if row.warehouse in allowed
		and stock.get((row.parent, row.warehouse), 0) < flt(row.warehouse_reorder_level)
	}
	return {
		"value": len(items),
		"fieldtype": "Int",
		"route": ["List", "Item"],
		"route_options": {"name": ["in", sorted(items)[:100]]},
	}


@frappe.whitelist()
def short_of_material(filters=None) -> dict:
	"""Running work orders, of those the caller may see, that need more of an item than its warehouse holds."""
	orders = frappe.get_list(
		"Work Order", filters=[["Work Order", *f] for f in RUNNING_ORDERS], pluck="name", limit=0
	)
	short = set()
	if orders:
		row, stock = frappe.qb.DocType("Work Order Item"), frappe.qb.DocType("Bin")
		needed = (
			frappe.qb.from_(row)
			.left_join(stock)
			.on((stock.item_code == row.item_code) & (stock.warehouse == row.source_warehouse))
			.select(
				row.parent,
				row.item_code,
				row.source_warehouse,
				Sum(row.transferred_qty).as_("moved"),
				Sum(row.consumed_qty).as_("used"),
				Sum(row.required_qty).as_("required"),
				stock.actual_qty,
			)
			.where(row.parent.isin(orders) & (row.source_warehouse != ""))
			.groupby(row.parent, row.item_code, row.source_warehouse)
		).run(as_dict=True)
		for line in needed:
			# material is moved to the shop floor first and used there, so the larger of the two has left the warehouse
			still = flt(line.required) - max(flt(line.moved), flt(line.used))
			if still > 0 and flt(line.actual_qty) < still:
				short.add(line.parent)
	return {
		"value": len(short),
		"fieldtype": "Int",
		"route": ["List", "Work Order"],
		"route_options": {"name": ["in", sorted(short)[:100]]},
	}


# The Sales CRM's leads
# ---------------------
# The CRM app shows a person their own leads only, unless they are a Sales Manager. The marketing team's figures (the owner is in that
# team too) count every lead. The records themselves stay as the CRM shows them: only totals leave this file. Nothing the caller sends
# goes into the queries that read every lead.


def counts_every_lead() -> bool:
	"""Marketing and the owner, unless the person is limited to some records: then they count what they may open."""
	if teams.TEAMS["marketing"].view_role not in frappe.get_roles():
		return False
	limits = frappe.permissions.get_user_permissions(frappe.session.user)
	linked = {"CRM Lead", *(f.options for f in frappe.get_meta("CRM Lead").get_link_fields())}
	return not linked.intersection(limits)


def _may_read_leads() -> None:
	frappe.has_permission("CRM Lead", "read", throw=True)
	if modules_state.is_blocked("CRM Lead"):
		frappe.throw(frappe._("This module is switched off or not part of your plan"), frappe.PermissionError)


def _lead_card(key: str) -> dict:
	_may_read_leads()
	card = CARDS[key]
	filters = [[card.doctype, *f] for f in card.filters]
	read = frappe.get_all if counts_every_lead() else frappe.get_list
	found = read(card.doctype, filters=filters, fields=[{"COUNT": "*", "as": "result"}], order_by=None)
	return {"value": found[0]["result"], "fieldtype": "Int", "route": ["List", "CRM Lead"]}


@frappe.whitelist()
def crm_leads_new(filters=None) -> dict:
	return _lead_card("crm_leads_new")


@frappe.whitelist()
def crm_leads_qualified(filters=None) -> dict:
	return _lead_card("crm_leads_qualified")


@frappe.whitelist()
def crm_leads_converted(filters=None) -> dict:
	return _lead_card("crm_leads_converted")


def lead_chart_of(name: str | None) -> Chart | None:
	"""The product's own chart of CRM leads with this record name, if it is one."""
	return next(
		(c for c in CHARTS.values() if c.doctype == "CRM Lead" and record_name(c.label) == name), None
	)


def lead_chart(
	chart: Chart, saved, timespan=None, time_interval=None, from_date=None, to_date=None
) -> dict | None:
	"""Every lead, in the shape Frappe's own chart method answers in."""
	_may_read_leads()
	if chart.kind == "Group By":
		rows = frappe.get_all(
			chart.doctype,
			fields=[f"{chart.group} as name", {"COUNT": "*", "as": "count"}],
			group_by=chart.group,
			order_by="count desc",
			ignore_ifnull=True,
		)
		if not rows:
			return None
		labels, values = [r["name"] for r in rows], [r["count"] for r in rows]
		return {"labels": labels, "datasets": [{"name": frappe._(saved.name), "values": values}]}

	timegrain = time_interval if time_interval in TIME_GRAINS else saved.time_interval
	timespan = timespan or saved.timespan
	if timespan == "Select Date Range":
		from_date = get_datetime(from_date or saved.from_date)
		to_date = get_datetime(to_date or saved.to_date)
	else:
		from_date = get_period_beginning(get_from_date_from_timespan(None, timespan), timegrain)
		to_date = now_datetime()
	from_date = from_date.strftime("%Y-%m-%d")
	data = frappe.get_all(
		chart.doctype,
		fields=[chart.date, {"SUM": "1"}, {"COUNT": "*"}],
		filters=[[chart.doctype, chart.date, ">=", from_date], [chart.doctype, chart.date, "<=", to_date]],
		group_by=chart.date,
		order_by=chart.date,
		as_list=True,
	)
	result = dashboard_chart.get_result(data, timegrain, from_date, to_date, chart.kind)
	return {
		"labels": [
			format_date(get_period(r[0], timegrain), parse_day_first=True)
			if timegrain in ("Daily", "Weekly")
			else get_period(r[0], timegrain)
			for r in result
		],
		"dates": [str(get_period_beginning(r[0], timegrain)) for r in result],
		"datasets": [{"name": frappe._(saved.name), "values": [r[1] for r in result]}],
	}
