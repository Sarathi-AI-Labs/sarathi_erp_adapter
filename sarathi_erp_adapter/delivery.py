# SPDX-License-Identifier: GPL-3.0-only
"""Delivery of outbox events to Core (story P4-02, architecture section 6.2 steps 2 and 3).

`enqueue_send` runs inside the document's transaction but queues the job with `enqueue_after_commit=True`: the job exists only if
the document really committed, and a rollback drops it. The job (`send`) posts one event to Core with a signed adapter-to-Core
token and marks the row Sent on a 202. Anything else leaves the row Failed with the reason and the time of the next attempt
(first step of the retry schedule); the sweeper, the full retry schedule and Dead are story P4-04. Core ignores a repeat of an
event_id, so a job that runs twice is harmless.
"""

import json

import frappe
import requests
from frappe.utils import add_to_date, now_datetime

from sarathi_erp_adapter import core_auth

QUEUE = "short"
TIMEOUT_SECONDS = 10
FIRST_RETRY_MINUTES = 1  # P4-04 replaces this with the full schedule


def enqueue_send(event_id: str) -> None:
	frappe.enqueue("sarathi_erp_adapter.delivery.send", queue=QUEUE, enqueue_after_commit=True, event_id=event_id,
	               job_id=f"sarathi-send-{event_id}", deduplicate=True)


def envelope(row: dict) -> dict:
	"""The contract EventEnvelope for an outbox row."""
	return {"event_id": row["event_id"], "event_type": row["event_type"], "event_version": row["event_version"],
	        "tenant": frappe.local.site, "aggregate_type": row["aggregate_type"], "aggregate_name": row["aggregate_name"],
	        "aggregate_version": row["aggregate_version"],
	        "occurred_at": frappe.utils.get_datetime(row["created_at"]).strftime("%Y-%m-%dT%H:%M:%SZ"),
	        "payload": json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"]}


def _fail(event_id: str, attempts: int, reason: str) -> None:
	frappe.db.set_value("Sarathi Outbox Event", event_id, {
		"status": "Failed", "attempt_count": attempts + 1, "last_error": reason[:140],
		"next_attempt_at": add_to_date(now_datetime(), minutes=FIRST_RETRY_MINUTES)})
	frappe.db.commit()


def send(event_id: str) -> str:
	"""Post one event; return the row's status afterwards. Never raises for a delivery problem."""
	row = frappe.db.get_value("Sarathi Outbox Event", event_id, ["*"], as_dict=True)
	if not row or row.status not in ("Pending", "Failed"):
		return row.status if row else "Missing"
	settings = frappe.get_single(core_auth.SETTINGS)
	if not settings.core_url:
		_fail(event_id, row.attempt_count, "Core URL is not set")
		return "Failed"
	try:
		resp = requests.post(f"{settings.core_url.rstrip('/')}/v1/events", json=envelope(row), timeout=TIMEOUT_SECONDS,
		                     headers={"Authorization": f"Bearer {core_auth.system_token()}"})
	except requests.RequestException as exc:
		_fail(event_id, row.attempt_count, f"{type(exc).__name__}")  # never the URL or token
		return "Failed"
	except frappe.ValidationError as exc:
		_fail(event_id, row.attempt_count, str(exc))
		return "Failed"
	if resp.status_code == 202:
		frappe.db.set_value("Sarathi Outbox Event", event_id, {"status": "Sent", "sent_at": now_datetime(), "last_error": None,
		                                                         "attempt_count": row.attempt_count + 1})
		frappe.db.commit()
		return "Sent"
	_fail(event_id, row.attempt_count, f"Core answered {resp.status_code}")
	return "Failed"
