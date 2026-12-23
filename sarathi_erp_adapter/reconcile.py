# SPDX-License-Identifier: GPL-3.0-only
"""Nightly reconciliation (story P4-06, architecture section 6.2 step 7).

Per tenant and per type, compare how many documents the ERP has and their exact `grand_total` sum with what Core holds
(`GET /v1/reconciliation`), store a `Sarathi Reconciliation Report` and, on any difference, log an error for the support team
(the Error Log). The report also says how many events are still undelivered, which usually explains a difference at once.
"""

import json

import frappe
import requests
from frappe.utils import now_datetime, today

from sarathi_erp_adapter import core_auth, totals, translators

TIMEOUT_SECONDS = 20


def erp_totals() -> dict:
	out = {}
	for kind in totals.SOURCES:
		total_count = 0
		total_sum = totals.money(0)
		for doctype in totals.doctypes_for(kind):
			count, total = frappe.db.sql(
				f"SELECT COUNT(*), COALESCE(SUM(grand_total), 0) FROM `tab{doctype}` WHERE docstatus IN (1, 2)"
			)[0]
			total_count += int(count)
			total_sum += totals.money(total)
		out[kind] = {"count": total_count, "total": translators.decimal(total_sum, "total")}
	return out


def core_totals() -> dict:
	settings = frappe.get_single(core_auth.SETTINGS)
	if not settings.core_url:
		raise RuntimeError("Core URL is not set")
	resp = requests.get(
		f"{settings.core_url.rstrip('/')}/v1/reconciliation",
		timeout=TIMEOUT_SECONDS,
		headers={"Authorization": f"Bearer {core_auth.system_token(('reconcile:read',))}"},
	)
	if resp.status_code != 200:
		raise RuntimeError(f"Core answered {resp.status_code}")
	return resp.json()["totals"]


def run() -> str:
	"""The scheduled job. Returns the report's status: Clean, Differs or Error."""
	erp = erp_totals()
	core, diffs, status, error = {}, [], "Clean", None
	try:
		core = core_totals()
		diffs = totals.differences(erp, core)
		status = "Differs" if diffs else "Clean"
	except (RuntimeError, requests.RequestException, ValueError, KeyError, frappe.ValidationError) as exc:
		status, error = (
			"Error",
			type(exc).__name__ if isinstance(exc, requests.RequestException) else str(exc)[:140],
		)
	undelivered = frappe.db.count("Sarathi Outbox Event", {"status": ["in", ["Pending", "Failed"]]})
	frappe.get_doc(
		{
			"doctype": "Sarathi Reconciliation Report",
			"run_date": today(),
			"ran_at": now_datetime(),
			"status": status,
			"differences": json.dumps(diffs),
			"error": error,
			"undelivered_events": undelivered,
			"erp_totals": json.dumps(erp, sort_keys=True),
			"core_totals": json.dumps(core, sort_keys=True),
		}
	).insert(ignore_permissions=True)
	if status != "Clean":
		frappe.log_error(
			title=f"Sarathi reconciliation {status.lower()}: {frappe.local.site}",
			message="\n".join(diffs or [error or ""]) + f"\nundelivered events: {undelivered}",
		)
	frappe.db.commit()
	return status
