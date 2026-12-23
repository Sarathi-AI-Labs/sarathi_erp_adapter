# SPDX-License-Identifier: GPL-3.0-only
"""Outbox support actions (story P4-05, architecture section 6.2): see Pending and Dead events and replay one, all Dead, or everything
since a time, without SQL. The screen is the DocType's list view with the buttons in `sarathi_outbox_event_list.js`; these are the
whitelisted methods behind them. Only users with the "Sarathi Support" role (or System Manager) may call them.

Replaying puts a row back to Pending with its attempts reset and its next attempt now, then queues the send job. A row that was
already Sent can be replayed too (a Core restored from a backup needs this): Core ignores an event_id it already has, and a newer
aggregate version is never overwritten by an older one, so a replay can repeat but never regress anything.
"""

import frappe
from frappe import _
from frappe.utils import get_datetime, now_datetime

from sarathi_erp_adapter import delivery

ROLE = "Sarathi Support"
DOCTYPE = "Sarathi Outbox Event"
MAX_REPLAY = 5000  # one call; a larger range is replayed in several calls so one click cannot queue an unbounded number of jobs


def _allowed() -> None:
	if not ({ROLE, "System Manager"} & set(frappe.get_roles())):
		frappe.throw(_("Only Sarathi Support may use the outbox screen."), frappe.PermissionError)


def _reset(names: list[str]) -> int:
	for name in names:
		frappe.db.set_value(
			DOCTYPE,
			name,
			{
				"status": "Pending",
				"attempt_count": 0,
				"next_attempt_at": now_datetime(),
				"last_error": None,
				"sent_at": None,
			},
		)
	frappe.db.commit()
	for name in names:  # after the commit, so the job finds the Pending row
		frappe.enqueue(
			"sarathi_erp_adapter.delivery.send",
			queue=delivery.QUEUE,
			event_id=name,
			job_id=f"sarathi-send-{name}",
			deduplicate=True,
		)
	return len(names)


@frappe.whitelist(methods=["GET"])
def summary() -> dict:
	"""How many events are in each status, the oldest unsent one, and the newest error."""
	_allowed()
	counts = {s: frappe.db.count(DOCTYPE, {"status": s}) for s in ("Pending", "Failed", "Dead", "Sent")}
	oldest = frappe.db.get_value(
		DOCTYPE, {"status": ["in", ["Pending", "Failed", "Dead"]]}, "created_at", order_by="created_at asc"
	)
	return {"counts": counts, "oldest_unsent": str(oldest) if oldest else None}


@frappe.whitelist(methods=["POST"])
def replay_event(event_id: str) -> dict:
	_allowed()
	if not isinstance(event_id, str) or not frappe.db.exists(DOCTYPE, event_id):
		frappe.throw(_("No such event."), frappe.DoesNotExistError)
	return {"replayed": _reset([event_id])}


@frappe.whitelist(methods=["POST"])
def replay_dead() -> dict:
	_allowed()
	names = frappe.get_all(
		DOCTYPE, {"status": "Dead"}, pluck="name", order_by="created_at asc", limit=MAX_REPLAY
	)
	return {"replayed": _reset(names), "more": frappe.db.count(DOCTYPE, {"status": "Dead"}) > len(names)}


@frappe.whitelist(methods=["POST"])
def replay_since(since: str) -> dict:
	"""Every event created at or after `since`, of any status (oldest first, at most 5,000 per call)."""
	_allowed()
	try:
		start = get_datetime(since)
	except Exception:
		frappe.throw(_("Give the time as YYYY-MM-DD HH:MM:SS."), frappe.ValidationError)
	if start > now_datetime():
		frappe.throw(_("That time is in the future."), frappe.ValidationError)
	rows = frappe.get_all(
		DOCTYPE, {"created_at": [">=", start]}, pluck="name", order_by="created_at asc", limit=MAX_REPLAY
	)
	more = frappe.db.count(DOCTYPE, {"created_at": [">=", start]}) > len(rows)
	return {"replayed": _reset(rows), "more": more}
