# SPDX-License-Identifier: GPL-3.0-only
"""Story P4-05 on a bench. Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_support"""

import uuid
from datetime import timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime

from sarathi_erp_adapter import delivery, support
from sarathi_erp_adapter.tests.test_core_auth import make_user, purge_fixtures

STATUSES = ("Pending", "Failed", "Dead", "Sent")


def event(status="Dead", age_minutes=0):
	eid = str(uuid.uuid4())
	frappe.get_doc(
		{
			"doctype": "Sarathi Outbox Event",
			"event_id": eid,
			"event_type": "invoice.submitted",
			"event_version": 1,
			"aggregate_type": "Sales Invoice",
			"aggregate_name": "T-" + eid[:6],
			"aggregate_version": 1,
			"payload": "{}",
			"status": status,
			"attempt_count": 10 if status == "Dead" else 0,
			"last_error": "Core answered 500" if status != "Sent" else None,
			"next_attempt_at": now_datetime(),
			"created_at": now_datetime() - timedelta(minutes=age_minutes),
		}
	).insert(ignore_permissions=True)
	return eid


class TestSupportScreen(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(purge_fixtures, now_datetime())

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		commit = mock.patch.object(frappe.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)
		enq = mock.patch("frappe.enqueue")
		self.enqueued = enq.start()
		self.addCleanup(enq.stop)
		frappe.set_user("Administrator")
		frappe.db.delete("Sarathi Outbox Event")  # inside the test's transaction, rolled back with it

	def test_the_role_exists_with_desk_access_and_read_only_on_the_outbox(self):
		self.assertEqual(frappe.db.get_value("Role", support.ROLE, "desk_access"), 1)
		perm = frappe.get_all(
			"DocPerm",
			{"parent": support.DOCTYPE, "role": support.ROLE},
			["read", "write", "create", "delete"],
		)
		self.assertEqual([(p.read, p.write, p.create, p.delete) for p in perm], [(1, 0, 0, 0)])

	def test_a_user_without_the_role_is_refused_every_action(self):
		user = make_user("p405.plain@example.com", ["Desk User"])
		frappe.set_user(user)
		for call in (
			support.summary,
			support.replay_dead,
			lambda: support.replay_event("x"),
			lambda: support.replay_since("2026-01-01 00:00:00"),
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_support_sees_the_counts_and_can_replay_one_dead_event(self):
		eid = event("Dead")
		event("Pending")
		user = make_user("p405.support@example.com", [support.ROLE])
		frappe.set_user(user)
		self.assertEqual(support.summary()["counts"], {"Pending": 1, "Failed": 0, "Dead": 1, "Sent": 0})
		self.assertEqual(support.replay_event(eid), {"replayed": 1})
		row = frappe.db.get_value(
			support.DOCTYPE, eid, ["status", "attempt_count", "last_error"], as_dict=True
		)
		self.assertEqual((row.status, row.attempt_count, row.last_error), ("Pending", 0, None))
		self.assertEqual(self.enqueued.call_args.kwargs["event_id"], eid)
		self.assertEqual(self.enqueued.call_args.kwargs["job_id"], f"sarathi-send-{eid}")

	def test_replay_all_dead_leaves_the_others_alone(self):
		dead = [event("Dead") for _ in range(3)]
		sent, failed = event("Sent"), event("Failed")
		self.assertEqual(support.replay_dead(), {"replayed": 3, "more": False})
		self.assertEqual({frappe.db.get_value(support.DOCTYPE, d, "status") for d in dead}, {"Pending"})
		self.assertEqual(frappe.db.get_value(support.DOCTYPE, sent, "status"), "Sent")
		self.assertEqual(frappe.db.get_value(support.DOCTYPE, failed, "status"), "Failed")

	def test_replay_since_takes_every_status_from_that_time_on_and_nothing_older(self):
		old = event("Sent", age_minutes=600)
		recent_sent, recent_dead = event("Sent", age_minutes=30), event("Dead", age_minutes=20)
		since = str(now_datetime() - timedelta(hours=1))
		self.assertEqual(support.replay_since(since)["replayed"], 2)
		self.assertEqual(frappe.db.get_value(support.DOCTYPE, old, "status"), "Sent")
		self.assertEqual(
			{frappe.db.get_value(support.DOCTYPE, e, "status") for e in (recent_sent, recent_dead)},
			{"Pending"},
		)

	def test_bad_input_is_refused(self):
		with self.assertRaises(frappe.DoesNotExistError):
			support.replay_event("no-such-event")
		with self.assertRaises(frappe.ValidationError):
			support.replay_since("not a time")
		with self.assertRaises(frappe.ValidationError):
			support.replay_since(str(now_datetime() + timedelta(days=1)))

	def test_a_replayed_dead_event_reaches_core_exactly_once_and_a_second_replay_changes_nothing_there(self):
		eid = event("Dead")
		support.replay_event(eid)
		posts = []

		class Resp:
			status_code = 202

		with (
			mock.patch.object(
				delivery.requests,
				"post",
				side_effect=lambda *a, **k: (posts.append(k["json"]["event_id"]), Resp())[1],
			),
			mock.patch.object(delivery.core_auth, "system_token", return_value="t"),
			mock.patch.object(
				delivery.frappe, "get_single", return_value=frappe._dict(core_url="http://core.invalid")
			),
		):
			self.assertEqual(delivery.send(eid), "Sent")
			self.assertEqual(delivery.send(eid), "Sent")  # the row is Sent now: nothing is posted again
		self.assertEqual(posts, [eid])
