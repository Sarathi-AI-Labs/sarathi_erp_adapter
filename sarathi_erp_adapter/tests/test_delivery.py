# SPDX-License-Identifier: GPL-3.0-only
"""Story P4-02: after-commit delivery on the short queue, signed token on each post.
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_delivery"""

from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import delivery, outbox
from sarathi_erp_adapter.tests.test_core_auth import pair


class FakeQueue:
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
		self.assertEqual((body["event_id"], body["tenant"], body["aggregate_version"]), (event_id, frappe.local.site, 1))
		row = frappe.db.get_value("Sarathi Outbox Event", event_id, ["status", "sent_at", "attempt_count"], as_dict=True)
		self.assertEqual((row.status, row.attempt_count), ("Sent", 1))
		self.assertIsNotNone(row.sent_at)

	def test_a_failure_keeps_the_row_for_a_retry_without_leaking_the_token_or_url(self):
		import requests
		event_id = self.event()
		frappe.db.commit()
		with mock.patch("requests.post", side_effect=requests.ConnectionError("http://core.invalid:8080 refused")):
			self.assertEqual(delivery.send(event_id), "Failed")
		row = frappe.db.get_value("Sarathi Outbox Event", event_id, ["status", "attempt_count", "last_error", "next_attempt_at"], as_dict=True)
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
