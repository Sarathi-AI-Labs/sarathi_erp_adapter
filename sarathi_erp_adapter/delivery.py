# SPDX-License-Identifier: GPL-3.0-only
"""Delivery of outbox events to Core (story P4-02, architecture section 6.2 steps 2 and 3).

`enqueue_send` runs inside the document's transaction but queues the job with `enqueue_after_commit=True`: the job exists only if
the document really committed, and a rollback drops it. The job (`send`) posts one event to Core with a signed adapter-to-Core
token and marks the row Sent on a 202. Anything else leaves the row Failed with the reason and the time of the next attempt
(the schedule is retry.py); the sweeper retries what is due, the 10th failure makes it Dead, and old Sent rows are cleaned (story P4-04). Core ignores a repeat of an
event_id, so a job that runs twice is harmless.
"""

import json

import frappe
import requests
from frappe.utils import now_datetime

from sarathi_erp_adapter import core_auth, outbox, retry, suspension

QUEUE = "short"
TIMEOUT_SECONDS = 10
SWEEP_BATCH = 100


def enqueue_send(event_id: str) -> None:
	frappe.enqueue(
		"sarathi_erp_adapter.delivery.send",
		queue=QUEUE,
		enqueue_after_commit=True,
		event_id=event_id,
		job_id=f"sarathi-send-{event_id}",
		deduplicate=True,
	)


def envelope(row: dict) -> dict:
	"""The contract EventEnvelope for an outbox row."""
	return {
		"event_id": row["event_id"],
		"event_type": row["event_type"],
		"event_version": row["event_version"],
		"tenant": frappe.local.site,
		"aggregate_type": row["aggregate_type"],
		"aggregate_name": row["aggregate_name"],
		"aggregate_version": row["aggregate_version"],
		"occurred_at": outbox.utc_text(row["created_at"]),
		"payload": json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"],
	}


def _fail(event_id: str, attempts: int, reason: str) -> str:
	status, next_at = retry.after_failure(attempts + 1, now_datetime())
	frappe.db.set_value(
		"Sarathi Outbox Event",
		event_id,
		{
			"status": status,
			"attempt_count": attempts + 1,
			"last_error": reason[:140],
			"next_attempt_at": next_at,
		},
	)
	frappe.db.commit()
	return status


def send(event_id: str) -> str:
	"""Post one event; return the row's status afterwards. Never raises for a delivery problem."""
	row = frappe.db.get_value("Sarathi Outbox Event", event_id, ["*"], as_dict=True)
	if not row or row.status not in ("Pending", "Failed"):
		return row.status if row else "Missing"
	if suspension.active():  # stays Pending; sweep() sends it after the client is resumed
		return row.status
	settings = frappe.get_single(core_auth.SETTINGS)
	if not settings.core_url:
		return _fail(event_id, row.attempt_count, "Core URL is not set")
	try:
		resp = requests.post(
			f"{settings.core_url.rstrip('/')}/v1/events",
			json=envelope(row),
			timeout=TIMEOUT_SECONDS,
			headers={"Authorization": f"Bearer {core_auth.system_token()}"},
		)
	except requests.RequestException as exc:
		return _fail(event_id, row.attempt_count, f"{type(exc).__name__}")  # never the URL or token
	except frappe.ValidationError as exc:
		return _fail(event_id, row.attempt_count, str(exc))
	if resp.status_code == 202:
		frappe.db.set_value(
			"Sarathi Outbox Event",
			event_id,
			{
				"status": "Sent",
				"sent_at": now_datetime(),
				"last_error": None,
				"attempt_count": row.attempt_count + 1,
			},
		)
		frappe.db.commit()
		return "Sent"
	return _fail(event_id, row.attempt_count, f"Core answered {resp.status_code}")


def sweep() -> int:
	"""Scheduled every 2 minutes: queue the send job for every Pending or Failed row whose time has come, so a job lost in a
	restart is still delivered. Returns how many were queued. Rows are queued in batches; the send job re-checks the row."""
	due = frappe.get_all(
		"Sarathi Outbox Event",
		filters={"status": ["in", ["Pending", "Failed"]], "next_attempt_at": ["<=", now_datetime()]},
		pluck="event_id",
		order_by="next_attempt_at",
		limit=SWEEP_BATCH,
	)
	for event_id in due:
		frappe.enqueue(
			"sarathi_erp_adapter.delivery.send",
			queue=QUEUE,
			event_id=event_id,
			job_id=f"sarathi-send-{event_id}",
			deduplicate=True,
		)
	return len(due)


def cleanup() -> int:
	"""Scheduled daily: delete Sent rows older than 90 days. Pending, Failed and Dead rows are never deleted."""
	old = frappe.get_all(
		"Sarathi Outbox Event",
		filters={"status": "Sent", "sent_at": ["<", retry.cleanup_cutoff(now_datetime())]},
		pluck="name",
		limit=5000,
	)
	for name in old:
		frappe.delete_doc("Sarathi Outbox Event", name, ignore_permissions=True, force=True)
	frappe.db.commit()
	return len(old)
