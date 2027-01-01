# SPDX-License-Identifier: GPL-3.0-only
"""Dashboard access checks (P10-01).

Dashboard charts follow the access of the person who looks at them. This replaces Frappe's chart method through
`override_whitelisted_methods`: heatmaps are answered here, with the person's access, and every other chart by Frappe.
"""

from datetime import datetime
from typing import Any

import frappe
from frappe import _
from frappe.desk.doctype.dashboard_chart import dashboard_chart
from frappe.query_builder.functions import Date, UnixTimestamp
from rq.exceptions import InvalidJobOperation

from sarathi_erp_adapter import team_dashboards


@frappe.whitelist()
def chart_get(
	chart_name: str | None = None,
	chart: str | dict[str, Any] | None = None,
	no_cache: bool | int | None = None,
	filters: str | list | dict[str, Any] | None = None,
	from_date: str | datetime | None = None,
	to_date: str | datetime | None = None,
	timespan: str | None = None,
	time_interval: str | None = None,
	heatmap_year: str | int | None = None,
	refresh: bool | int | None = None,
):
	asked = _asked_for(chart_name, chart)
	if asked.type == "Heatmap" and asked.chart_type != "Group By":
		return heatmap(asked, filters, heatmap_year)
	# the team's charts of CRM leads count every lead for marketing and the owner; with filters of the person's own, Frappe answers
	leads = team_dashboards.lead_chart_of(chart_name)
	if leads and not frappe.parse_json(filters or None) and team_dashboards.counts_every_lead():
		return team_dashboards.lead_chart(leads, asked, timespan, time_interval, from_date, to_date)
	args = {
		"chart_name": chart_name,
		"chart": chart,
		"no_cache": no_cache,
		"filters": filters,
		"from_date": from_date,
		"to_date": to_date,
		"timespan": timespan,
		"time_interval": time_interval,
		"heatmap_year": heatmap_year,
		"refresh": refresh,
	}
	try:
		return dashboard_chart.get(**args)
	except InvalidJobOperation:
		# Many people read the same chart at the same instant, and Frappe's job that notes the time tripped over another one. That
		# one has noted it, so read the figures again without the note.
		before, frappe.flags.read_only = frappe.flags.read_only, True
		try:
			return dashboard_chart.get(**args)
		finally:
			frappe.flags.read_only = before


def _asked_for(chart_name, chart):
	"""The saved chart, or the one described in the request."""
	if chart_name:
		return frappe.get_doc("Dashboard Chart", chart_name)
	try:
		described = frappe.parse_json(chart or None)
	except ValueError:
		described = None
	if not described or not isinstance(described, dict):
		frappe.throw(_("Choose a chart."))
	return frappe._dict(described)


def heatmap(chart, filters, year) -> dict:
	"""One figure for each day of a year, as Frappe's `get_heatmap_chart_config` gives it."""
	doctype, parent = chart.document_type, chart.parent_document_type or None
	frappe.has_permission(doctype, "read", parent_doctype=parent, throw=True)

	filters = frappe.parse_json(filters or None) or frappe.parse_json(chart.filters_json or None) or []
	if isinstance(filters, dict):
		filters = [[doctype, field, "=", value] for field, value in filters.items()]
	year = frappe.utils.cint(year or chart.heatmap_year) or frappe.utils.getdate().year
	filters = [
		*filters,
		[doctype, "docstatus", "<", 2],
		[doctype, chart.based_on, ">", f"{year}-01-01"],
		[doctype, chart.based_on, "<", f"{year + 1}-01-01"],
	]
	day = UnixTimestamp(Date(frappe.qb.DocType(doctype)[chart.based_on]))
	query = frappe.qb.get_query(
		doctype,
		fields=[day, {dashboard_chart.get_aggregate_function(chart.chart_type): chart.value_based_on or "1"}],
		filters=filters,
		parent_doctype=parent,
		ignore_permissions=False,
	)
	return {"labels": [], "dataPoints": dict(query.groupby(day).orderby(day).run(as_list=True))}
