# SPDX-License-Identifier: GPL-3.0-only
"""Story P4-02: after-commit delivery on the short queue, signed token on each post.
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_delivery"""

from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import delivery, outbox
from sarathi_erp_adapter.tests.test_core_auth import pair


class FakeQueue:
	count = 0  # Frappe reads the queue length before it enqueues

	def __init__(self):
		self.jobs = []

	def enqueue_call(self, *args, **kwargs):
		self.jobs.append((args, kwargs))
		return mock.MagicMock()


class TestDelivery(IntegrationTestCase):
	def setUp(self):
		self.agg = "TEST-" + frappe.generate_hash(length=8)
		priv, _pub = pair()
		_cpriv, cpub = pair()
		from sarathi_erp_adapter import core_auth

		core_auth.set_keys("adapter-t-1", priv, "core-t-1", cpub, "http://core.invalid:8080")

	def tearDown(self):
		frappe.db.delete("Sarathi Outbox Event", {"aggregate_name": ["like", "TEST-%"]})
		frappe.db.delete("Sarathi Aggregate Version", {"aggregate_name": ["like", "%TEST-%"]})
		frappe.db.commit()

	def event(self):
		return outbox.record_event("invoice.submitted", "invoice", self.agg, {"x": 1})

	def test_no_job_is_enqueued_when_the_transaction_rolls_back_and_one_is_after_commit(self):
		queue = FakeQueue()
		with mock.patch("frappe.utils.background_jobs.get_queue", return_value=queue):
			delivery.enqueue_send(self.event())
			frappe.db.rollback()
			self.assertEqual(queue.jobs, [], "rolled back: nothing queued")
			delivery.enqueue_send(self.event())
			self.assertEqual(queue.jobs, [], "not yet committed: nothing queued")
			frappe.db.commit()
			self.assertEqual(len(queue.jobs), 1)

	def test_the_job_goes_to_the_short_queue(self):
		with mock.patch("frappe.enqueue") as enq:
			delivery.enqueue_send("abc")
		self.assertEqual(enq.call_args.kwargs["queue"], "short")
		self.assertTrue(enq.call_args.kwargs["enqueue_after_commit"])

	def test_a_202_marks_the_row_sent_and_the_post_carries_a_signed_token_and_the_contract_envelope(self):
		event_id = self.event()
		frappe.db.commit()
		resp = mock.MagicMock(status_code=202)
		with mock.patch("requests.post", return_value=resp) as post:
			self.assertEqual(delivery.send(event_id), "Sent")
		url = post.call_args.args[0]
		self.assertEqual(url, "http://core.invalid:8080/v1/events")
		self.assertTrue(post.call_args.kwargs["headers"]["Authorization"].startswith("Bearer eyJ"))
		body = post.call_args.kwargs["json"]
		self.assertEqual(
			(body["event_id"], body["tenant"], body["aggregate_version"]), (event_id, frappe.local.site, 1)
		)
		row = frappe.db.get_value(
			"Sarathi Outbox Event", event_id, ["status", "sent_at", "attempt_count"], as_dict=True
		)
		self.assertEqual((row.status, row.attempt_count), ("Sent", 1))
		self.assertIsNotNone(row.sent_at)

	def test_a_failure_keeps_the_row_for_a_retry_without_leaking_the_token_or_url(self):
		import requests

		event_id = self.event()
		frappe.db.commit()
		with mock.patch(
			"requests.post", side_effect=requests.ConnectionError("http://core.invalid:8080 refused")
		):
			self.assertEqual(delivery.send(event_id), "Failed")
		row = frappe.db.get_value(
			"Sarathi Outbox Event",
			event_id,
			["status", "attempt_count", "last_error", "next_attempt_at"],
			as_dict=True,
		)
		self.assertEqual((row.status, row.attempt_count, row.last_error), ("Failed", 1, "ConnectionError"))
		self.assertIsNotNone(row.next_attempt_at)

	def test_a_core_error_status_is_a_failure_and_a_sent_row_is_never_sent_again(self):
		event_id = self.event()
		frappe.db.commit()
		with mock.patch("requests.post", return_value=mock.MagicMock(status_code=500)):
			self.assertEqual(delivery.send(event_id), "Failed")
		with mock.patch("requests.post", return_value=mock.MagicMock(status_code=202)):
			self.assertEqual(delivery.send(event_id), "Sent")
		with mock.patch("requests.post") as post:
			self.assertEqual(delivery.send(event_id), "Sent")
		post.assert_not_called()


class TestSweeperAndCleanup(IntegrationTestCase):
	def setUp(self):
		self.agg = "TEST-" + frappe.generate_hash(length=8)

	def tearDown(self):
		frappe.db.delete("Sarathi Outbox Event", {"aggregate_name": ["like", "TEST-%"]})
		frappe.db.delete("Sarathi Aggregate Version", {"aggregate_name": ["like", "%TEST-%"]})
		frappe.db.commit()

	def row(self, **values):
		event_id = outbox.record_event(
			"invoice.submitted", "invoice", self.agg + frappe.generate_hash(length=4), {}
		)
		frappe.db.set_value("Sarathi Outbox Event", event_id, values)
		frappe.db.commit()
		return event_id

	def test_the_sweeper_queues_only_due_pending_and_failed_rows(self):
		from frappe.utils import add_to_date, now_datetime

		past, future = add_to_date(now_datetime(), minutes=-5), add_to_date(now_datetime(), hours=1)
		due1 = self.row(status="Pending", next_attempt_at=past)
		due2 = self.row(status="Failed", next_attempt_at=past)
		self.row(status="Pending", next_attempt_at=future)
		self.row(status="Sent", next_attempt_at=past)
		self.row(status="Dead", next_attempt_at=past)
		with mock.patch("frappe.enqueue") as enq:
			delivery.sweep()
		queued = {c.kwargs["event_id"] for c in enq.call_args_list}
		self.assertTrue({due1, due2} <= queued)
		self.assertEqual(
			len(
				[
					q
					for q in queued
					if frappe.db.get_value("Sarathi Outbox Event", q, "aggregate_name").startswith("TEST-")
				]
			),
			2,
		)

	def test_the_tenth_failure_parks_the_row_as_dead(self):
		event_id = self.row(status="Failed", attempt_count=9)
		with mock.patch("requests.post", return_value=mock.MagicMock(status_code=500)):
			self.assertEqual(delivery.send(event_id), "Dead")
		self.assertEqual(frappe.db.get_value("Sarathi Outbox Event", event_id, "status"), "Dead")
		with mock.patch("requests.post") as post:
			delivery.send(event_id)
		post.assert_not_called()

	def test_cleanup_deletes_only_sent_rows_older_than_90_days(self):
		from frappe.utils import add_to_date, now_datetime

		old, recent = add_to_date(now_datetime(), days=-91), add_to_date(now_datetime(), days=-89)
		old_sent = self.row(status="Sent", sent_at=old)
		new_sent = self.row(status="Sent", sent_at=recent)
		old_dead = self.row(status="Dead", sent_at=old)
		old_pending = self.row(status="Pending", sent_at=old)
		delivery.cleanup()
		self.assertFalse(frappe.db.exists("Sarathi Outbox Event", old_sent))
		for kept in (new_sent, old_dead, old_pending):
			self.assertTrue(frappe.db.exists("Sarathi Outbox Event", kept))
