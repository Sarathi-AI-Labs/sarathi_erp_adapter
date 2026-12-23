# SPDX-License-Identifier: GPL-3.0-only
"""The outbox (story P4-01, architecture section 6.1).

`record_event` writes one `Sarathi Outbox Event` row in the SAME database transaction as the document that caused it, so a
committed document always has its event and a rolled-back one leaves none. The aggregate version (the counter Core uses to
ignore stale events) lives in `Sarathi Aggregate Version`, increased by one with a single `INSERT ... ON DUPLICATE KEY UPDATE`
in that same transaction: two concurrent changes of one document serialise on that row, so versions never repeat or skip.

The hooks queue the send job after commit (delivery.py, P4-02); sweeper, retries and Dead are story P4-04. A row starts as Pending.
The payload is built by `translate` through the contract translators (story P4-07).
"""

import hashlib
import json
import uuid

import frappe
from frappe.utils import now_datetime

from sarathi_erp_adapter import delivery, translators

EVENT_VERSION = 1


def _key(aggregate_type: str, aggregate_name: str) -> str:
	return hashlib.sha256(f"{aggregate_type}\0{aggregate_name}".encode()).hexdigest()[:40]


def next_version(aggregate_type: str, aggregate_name: str) -> int:
	"""Increase the aggregate's counter by one (1 for a new aggregate) inside the current transaction and return it."""
	now = now_datetime()
	frappe.db.sql(
		"""INSERT INTO `tabSarathi Aggregate Version`
		(name, creation, modified, modified_by, owner, docstatus, idx, aggregate_type, aggregate_name, version)
		VALUES (%(name)s, %(now)s, %(now)s, %(user)s, %(user)s, 0, 0, %(type)s, %(agg)s, 1)
		ON DUPLICATE KEY UPDATE version = version + 1, modified = %(now)s""",
		{
			"name": _key(aggregate_type, aggregate_name),
			"now": now,
			"user": frappe.session.user,
			"type": aggregate_type,
			"agg": aggregate_name,
		},
	)
	# the upsert holds the row lock until commit, so this read is the value this transaction just wrote
	return int(
		frappe.db.get_value("Sarathi Aggregate Version", _key(aggregate_type, aggregate_name), "version")
	)


def current_version(aggregate_type: str, aggregate_name: str) -> int:
	"""The aggregate's counter, creating it at 1 for a document that existed before the outbox did (so a snapshot row always has
	a version, and every later event is higher). Does not change an existing counter."""
	now = now_datetime()
	frappe.db.sql(
		"""INSERT INTO `tabSarathi Aggregate Version`
		(name, creation, modified, modified_by, owner, docstatus, idx, aggregate_type, aggregate_name, version)
		VALUES (%(name)s, %(now)s, %(now)s, %(user)s, %(user)s, 0, 0, %(type)s, %(agg)s, 1)
		ON DUPLICATE KEY UPDATE version = version""",
		{
			"name": _key(aggregate_type, aggregate_name),
			"now": now,
			"user": frappe.session.user,
			"type": aggregate_type,
			"agg": aggregate_name,
		},
	)
	return int(
		frappe.db.get_value("Sarathi Aggregate Version", _key(aggregate_type, aggregate_name), "version")
	)


def record_event(event_type: str, aggregate_type: str, aggregate_name: str, payload: dict) -> str:
	"""Write the aggregate version and the Pending outbox row; return the event id. Never commits."""
	version = next_version(aggregate_type, aggregate_name)
	event_id = str(uuid.uuid4())
	frappe.get_doc(
		{
			"doctype": "Sarathi Outbox Event",
			"event_id": event_id,
			"event_type": event_type,
			"event_version": EVENT_VERSION,
			"aggregate_type": aggregate_type,
			"aggregate_name": aggregate_name,
			"aggregate_version": version,
			"payload": json.dumps(payload, default=str, sort_keys=True),
			"status": "Pending",
			"attempt_count": 0,
			"next_attempt_at": now_datetime(),
			"created_at": now_datetime(),
		}
	).insert(ignore_permissions=True)
	return event_id


def translate(event_type: str, doc) -> dict:
	"""The event payload for a document, in the contract vocabulary (translators.py, story P4-07). A document that cannot be
	translated raises TranslationError, which aborts the document's transaction: no event is better than a wrong one."""
	return translators.translate(event_type, doc.as_dict())


# ---- doc_events hooks (hooks.py) ----------------------------------------------------------------------------------------


def _emit(event_type: str, aggregate_type: str):
	def hook(doc, method=None):
		event_id = record_event(event_type, aggregate_type, doc.name, translate(event_type, doc))
		delivery.enqueue_send(event_id)

	hook.__name__ = f"emit_{event_type.replace('.', '_')}"
	return hook


_emit_invoice_submitted = _emit("invoice.submitted", "invoice")


def invoice_submitted(doc, method=None):
	"""Sales and Purchase Invoices are one `invoice` aggregate keyed by number. ERPNext's default series differ (SINV, PINV), but a
	custom series can give both the same number, and their versions would merge. Refuse that at submit, with a clear message.
	Cancelling is never refused: an invoice that already shares a number must stay cancellable."""
	other = {"Sales Invoice": "Purchase Invoice", "Purchase Invoice": "Sales Invoice"}.get(doc.doctype)
	if other and frappe.db.exists(other, doc.name):
		frappe.throw(
			f"{doc.doctype} {doc.name} has the same number as a {other}. Give the two kinds different naming series: "
			"Sarathi tracks invoices by number.",
			frappe.ValidationError,
		)
	_emit_invoice_submitted(doc, method)


invoice_cancelled = _emit("invoice.cancelled", "invoice")
stock_entry_submitted = _emit("stock_entry.submitted", "stock_entry")
work_order_updated = _emit("work_order.updated", "work_order")


def last_sent_event():
	"""The id of the most recently Sent outbox event, or None. The restore check compares it before and after (scripts/deploy.py)."""
	rows = frappe.get_all(
		"Sarathi Outbox Event",
		filters={"status": "Sent"},
		fields=["event_id"],
		order_by="creation desc",
		limit_page_length=1,
	)
	return rows[0].event_id if rows else None


def utc_text(value) -> str:
	"""A stored outbox time (naive, in the site's time zone) as the UTC text the contract wants."""
	from datetime import UTC
	from zoneinfo import ZoneInfo

	local = frappe.utils.get_datetime(value).replace(tzinfo=ZoneInfo(frappe.utils.get_system_timezone()))
	return local.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
