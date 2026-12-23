# SPDX-License-Identifier: GPL-3.0-only
"""The outbox (story P4-01, architecture section 6.1).
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_outbox"""

import json

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import outbox


class TestOutbox(IntegrationTestCase):
	def setUp(self):
		self.agg = "TEST-" + frappe.generate_hash(length=8)

	def rows(self, agg=None):
		return frappe.get_all(
			"Sarathi Outbox Event",
			filters={"aggregate_name": agg or self.agg},
			fields=["event_id", "event_type", "aggregate_version", "status", "attempt_count", "payload"],
			order_by="aggregate_version",
		)

	def test_the_doctype_has_every_field_of_section_6_1(self):
		have = {f.fieldname for f in frappe.get_meta("Sarathi Outbox Event").fields}
		self.assertTrue(
			{
				"event_id",
				"event_type",
				"event_version",
				"aggregate_type",
				"aggregate_name",
				"aggregate_version",
				"payload",
				"status",
				"attempt_count",
				"next_attempt_at",
				"last_error",
				"created_at",
				"sent_at",
			}
			<= have
		)
		self.assertEqual(
			frappe.get_meta("Sarathi Outbox Event").get_field("status").options.split("\n"),
			["Pending", "Sent", "Failed", "Dead"],
		)

	def test_a_recorded_event_is_pending_with_the_contract_envelope_fields(self):
		event_id = outbox.record_event("invoice.submitted", "invoice", self.agg, {"x": 1})
		(row,) = self.rows()
		self.assertEqual(
			(row.event_id, row.event_type, row.status, row.attempt_count),
			(event_id, "invoice.submitted", "Pending", 0),
		)
		self.assertEqual(json.loads(row.payload), {"x": 1})

	def test_version_increments_by_one_per_change(self):
		for expected in (1, 2, 3):
			outbox.record_event("invoice.submitted", "invoice", self.agg, {})
			self.assertEqual(self.rows()[-1].aggregate_version, expected)
		self.assertEqual(
			outbox.next_version("invoice", "OTHER-" + self.agg), 1, "each document has its own counter"
		)

	def test_rollback_of_the_document_leaves_no_outbox_row_and_no_version_step(self):
		outbox.record_event("invoice.submitted", "invoice", self.agg, {})
		frappe.db.commit()  # the committed first change
		outbox.record_event("invoice.submitted", "invoice", self.agg, {})
		self.assertEqual(len(self.rows()), 2)
		frappe.db.rollback()  # the document's transaction fails
		self.assertEqual([r.aggregate_version for r in self.rows()], [1])
		outbox.record_event("invoice.submitted", "invoice", self.agg, {})
		self.assertEqual(
			[r.aggregate_version for r in self.rows()],
			[1, 2],
			"the rolled-back version is reused, none is skipped",
		)

	def tearDown(self):
		frappe.db.delete("Sarathi Outbox Event", {"aggregate_name": ["like", "TEST-%"]})
		frappe.db.delete("Sarathi Aggregate Version", {"aggregate_name": ["like", "%TEST-%"]})
		frappe.db.commit()

	def test_the_hooks_are_registered_for_the_first_three_event_types(self):
		hooks = frappe.get_hooks("doc_events")
		self.assertIn("sarathi_erp_adapter.outbox.invoice_submitted", hooks["Sales Invoice"]["on_submit"])
		self.assertIn("sarathi_erp_adapter.outbox.invoice_submitted", hooks["Purchase Invoice"]["on_submit"])
		self.assertIn("sarathi_erp_adapter.outbox.invoice_cancelled", hooks["Purchase Invoice"]["on_cancel"])
		self.assertIn("sarathi_erp_adapter.outbox.stock_entry_submitted", hooks["Stock Entry"]["on_submit"])
		self.assertIn("sarathi_erp_adapter.outbox.work_order_updated", hooks["Work Order"]["on_update"])

	def test_a_purchase_invoice_hook_writes_an_invoice_event_with_kind_purchase(self):
		doc = frappe._dict(
			doctype="Purchase Invoice",
			name=self.agg,
			supplier="SUP-1",
			supplier_name="Acme Supplies",
			posting_date="2026-12-21",
			currency="INR",
			net_total=500,
			total_taxes_and_charges=90,
			grand_total=590,
			outstanding_amount=590,
			status="Unpaid",
			is_return=0,
			items=[frappe._dict(item_code="X-1", item_name="Item X", qty=5, uom="Nos", rate=100, amount=500)],
		)
		doc.as_dict = lambda: dict(doc)
		outbox.invoice_submitted(doc)
		(row,) = self.rows()
		self.assertEqual(row.event_type, "invoice.submitted")
		payload = json.loads(row.payload)
		self.assertEqual(
			(payload["invoice_number"], payload["kind"], payload["party"]["code"]),
			(self.agg, "purchase", "SUP-1"),
		)

	def test_a_sales_and_a_purchase_invoice_with_one_number_are_refused_not_merged(self):
		"""Both kinds are one `invoice` aggregate keyed by number, so a shared number (a custom naming series) would merge their versions."""
		from unittest import mock

		doc = frappe._dict(
			doctype="Purchase Invoice",
			name=self.agg,
			supplier="SUP-1",
			supplier_name="Acme",
			posting_date="2026-12-21",
			currency="INR",
			net_total=1,
			total_taxes_and_charges=0,
			grand_total=1,
			outstanding_amount=1,
			status="Unpaid",
			is_return=0,
			items=[frappe._dict(item_code="X-1", item_name="X", qty=1, uom="Nos", rate=1, amount=1)],
		)
		doc.as_dict = lambda: dict(doc)
		with mock.patch.object(frappe.db, "exists", side_effect=lambda dt, name=None: dt == "Sales Invoice"):
			with self.assertRaises(frappe.ValidationError) as ctx:
				outbox.invoice_submitted(doc)
			self.assertEqual(self.rows(), [])
			outbox.invoice_cancelled(doc)  # never refused: a clash that already exists must stay cancellable
		self.assertIn("Sales Invoice", str(ctx.exception))
		self.assertEqual([r.event_type for r in self.rows()], ["invoice.cancelled"])

	def test_a_hook_writes_the_event_for_its_document(self):
		doc = frappe._dict(
			doctype="Stock Entry",
			name=self.agg,
			purpose="Material Transfer",
			posting_date="2026-12-19",
			items=[frappe._dict(item_code="X-1", qty=1, uom="Nos", s_warehouse="A", t_warehouse="B")],
		)
		doc.as_dict = lambda: dict(doc)
		outbox.stock_entry_submitted(doc)
		(row,) = self.rows()
		self.assertEqual(row.event_type, "stock_entry.submitted")
		self.assertEqual(json.loads(row.payload)["entry_number"], self.agg)

	def test_occurred_at_is_utc_whatever_time_zone_the_site_keeps(self):
		from unittest import mock

		with mock.patch.object(frappe.utils, "get_system_timezone", return_value="Asia/Kolkata"):
			self.assertEqual(outbox.utc_text("2026-12-20 10:30:00"), "2026-12-20T05:00:00Z")
		with mock.patch.object(frappe.utils, "get_system_timezone", return_value="UTC"):
			self.assertEqual(outbox.utc_text("2026-12-20 10:30:00"), "2026-12-20T10:30:00Z")

	def test_last_sent_event_names_the_newest_sent_event_or_none(self):
		before = outbox.last_sent_event()
		self.assertTrue(before is None or isinstance(before, str))
		event = outbox.record_event(
			"stock_entry.submitted",
			"stock_entry",
			self.agg,
			{
				"entry_number": self.agg,
				"purpose": "Material Transfer",
				"posting_date": "2026-12-19",
				"lines": [],
			},
		)
		frappe.db.set_value(
			"Sarathi Outbox Event", event, {"status": "Sent", "sent_at": frappe.utils.now_datetime()}
		)
		self.assertEqual(outbox.last_sent_event(), event)
