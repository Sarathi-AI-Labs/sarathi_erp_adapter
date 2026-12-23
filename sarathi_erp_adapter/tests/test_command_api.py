# SPDX-License-Identifier: GPL-3.0-only
"""Story P4-10 on a bench: idempotency, rejections, the log. Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_command_api"""

import json
import uuid

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import command_api, command_rules


def claims(user=None):
	return {"user": user or f"sarathi-core@{frappe.local.site}", "capabilities": ["commands:run"]}


def command(**kw):
	c = {
		"command_id": str(uuid.uuid4()),
		"command_type": "workorder.propose",
		"command_version": 1,
		"tenant": frappe.local.site,
		"mode": "autonomous",
		"issued_at": "2026-12-19T09:00:00Z",
		"payload": {"item_code": "X"},
	}
	c.update(kw)
	return c


class TestBodyLimits(IntegrationTestCase):
	def test_an_oversized_or_unparseable_body_is_refused_before_anything_is_stored(self):
		self.assertEqual(
			command_api.parse_body(b"x" * (command_api.MAX_BODY_BYTES + 1)),
			(None, (413, "the command is too large")),
		)
		self.assertEqual(command_api.parse_body(b"{not json")[1][0], 400)
		self.assertEqual(command_api.parse_body(b'{"a": 1}'), ({"a": 1}, None))
		self.assertEqual(
			command_api.parse_body(b""), (None, None)
		)  # empty reads as null, which the caller then rejects as a bad command


class TestCommandApi(IntegrationTestCase):
	def setUp(self):
		self.saved = dict(command_api.HANDLERS)
		self.calls = []

		def handler(raw, ctx):
			self.calls.append(raw["command_id"])
			return {"document_type": "Work Order", "document_name": "WO-TEST-1"}

		command_api.register("workorder.propose", 1, handler)

	def tearDown(self):
		command_api.HANDLERS.clear()
		command_api.HANDLERS.update(self.saved)
		frappe.db.delete("Sarathi Command Log", {"command_type": ["like", "%"]})
		frappe.db.commit()

	def rows(self, command_id):
		return frappe.get_all(
			"Sarathi Command Log", filters={"name": command_id}, fields=["status", "document_name", "actor"]
		)

	def test_a_command_runs_once_and_is_logged_with_its_result(self):
		c = command()
		out = command_api.execute(c, claims())
		self.assertEqual(
			(out["status"], out["document"]),
			("created", {"document_type": "Work Order", "document_name": "WO-TEST-1", "state": "draft"}),
		)
		(row,) = self.rows(c["command_id"])
		self.assertEqual((row.status, row.document_name), ("Created", "WO-TEST-1"))

	def test_a_duplicate_idempotency_key_returns_the_first_result_and_runs_nothing_again(self):
		c = command()
		first = command_api.execute(c, claims())
		again = command_api.execute(c, claims())
		self.assertEqual(again["status"], "duplicate")
		self.assertEqual(
			{k: v for k, v in again.items() if k != "status"},
			{k: v for k, v in first.items() if k != "status"},
		)
		self.assertEqual(self.calls, [c["command_id"]])
		self.assertEqual(len(self.rows(c["command_id"])), 1)

	def test_an_unknown_command_type_or_version_is_rejected_and_logged_not_run(self):
		for patch, code in (
			({"command_type": "invoice.delete"}, "unknown_command_type"),
			({"command_version": 9}, "unsupported_version"),
			({"tenant": "other.example.com"}, "wrong_tenant"),
		):
			c = command(**patch)
			out = command_api.execute(c, claims())
			self.assertEqual((out["status"], out["error"]["code"]), ("rejected", code))
			self.assertEqual(self.rows(c["command_id"])[0].status, "Rejected")
		self.assertEqual(self.calls, [])

	def test_a_handler_that_refuses_gives_a_rejected_result(self):
		def refuse(raw, ctx):
			raise command_rules.Rejected("not_allowed", "this user may not")

		command_api.register("workorder.propose", 1, refuse)
		self.assertEqual(command_api.execute(command(), claims())["error"]["code"], "not_allowed")

	def test_a_crashing_handler_fails_cleanly_leaves_no_half_document_and_hides_the_error(self):
		def boom(raw, ctx):
			frappe.db.sql("select 1")
			raise ValueError("secret detail 12345")

		command_api.register("workorder.propose", 1, boom)
		c = command()
		out = command_api.execute(c, claims())
		self.assertEqual((out["status"], out["error"]["code"]), ("failed", "internal_error"))
		self.assertNotIn("12345", json.dumps(out))
		self.assertEqual(self.rows(c["command_id"])[0].status, "Failed")

	def test_a_type_without_a_handler_is_failed_not_implemented(self):
		command_api.HANDLERS.clear()
		out = command_api.execute(command(), claims())
		self.assertEqual((out["status"], out["error"]["code"]), ("failed", "not_implemented"))
