# SPDX-License-Identifier: GPL-3.0-only
"""The snapshot API Core bootstraps from (story P4-08, architecture section 6.4), and the replay and totals reads beside it.

Three tenant-wide reads, all behind Core's service token (`snapshot:read`, user `sarathi-core@<site>`); a person's token never works:

* `snapshot_page`: documents in contract format, one page at a time (keyset on the name, at most 500 per page, so the ERP is never
  held by one long query). **Every row carries its `aggregate_version`**; a document that predates the outbox gets version 1.
* `events_page`: outbox events created after a time, in contract envelopes (what Core replays after T0 minus 2 hours).
* `totals`: counts and exact sums per type (story P4-06).
Run these from Core's job on the long queue; each call is short and commits nothing but missing versions.
"""

import frappe

from sarathi_erp_adapter import core_auth, delivery, outbox, reconcile, totals, translators


def _guard():
	core_auth.require_service(core_auth.bearer(), "snapshot:read")


@frappe.whitelist(allow_guest=True, methods=["POST"])
def snapshot_page(aggregate_type: str = "invoice", after: str | None = None, limit: int = 200) -> dict:
	_guard()
	return page(aggregate_type, after, limit)


def page(aggregate_type: str, after: str | None, limit) -> dict:
	doctype = totals.SOURCES.get(aggregate_type)
	if not doctype:
		frappe.throw(f"unknown aggregate_type {aggregate_type!r}", frappe.ValidationError)
	limit = totals.clamp_limit(limit)
	filters = {"docstatus": ["in", [1, 2]]}
	if after:
		filters["name"] = [">", after]
	names = frappe.get_all(doctype, filters=filters, pluck="name", order_by="name asc", limit=limit)
	rows = []
	for name in names:
		doc = frappe.get_doc(doctype, name)
		event_type = "invoice.cancelled" if doc.docstatus == 2 else "invoice.submitted"
		rows.append({"aggregate_type": aggregate_type, "aggregate_name": name,
		             "aggregate_version": outbox.current_version(aggregate_type, name),
		             "payload": translators.translate(event_type, doc.as_dict())})
	frappe.db.commit()  # the versions created for documents that predate the outbox
	return {"rows": rows, "next": names[-1] if len(names) == limit else None}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def events_page(since: str, after: str | None = None, limit: int = 200) -> dict:
	_guard()
	limit = totals.clamp_limit(limit)
	cursor_time, _, cursor_id = (after or "").partition("|")
	rows = frappe.db.sql(
		"""SELECT * FROM `tabSarathi Outbox Event` WHERE created_at > %(since)s
		AND (%(ct)s = '' OR created_at > %(ct)s OR (created_at = %(ct)s AND name > %(ci)s))
		ORDER BY created_at, name LIMIT %(limit)s""",
		{"since": since, "ct": cursor_time, "ci": cursor_id, "limit": limit}, as_dict=True)
	envelopes = [delivery.envelope(r) for r in rows]
	last = rows[-1] if len(rows) == limit else None
	return {"events": envelopes, "next": f"{last.created_at}|{last.name}" if last else None}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def totals_now() -> dict:
	_guard()
	return reconcile.erp_totals()
