# SPDX-License-Identifier: GPL-3.0-only
"""Stories P4-08 and P4-06 on a bench: snapshot paging with versions, the service guard, nightly reconciliation.
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_snapshot"""

import json
from decimal import Decimal
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import core_auth, reconcile, snapshot
from sarathi_erp_adapter.tests.test_core_auth import _company, _invoice, pair, purge_fixtures
from sarathi_erp_adapter.tests.test_core_tokens_support import forge


class TestSnapshotAndReconcile(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(purge_fixtures, frappe.utils.now_datetime())
		frappe.set_user("Administrator")
		cls.company = _company("P408 Co", "P8")
		cls.names = []
		for _ in range(18):
			name = _invoice(cls.company)
			frappe.db.set_value("Sales Invoice", name, {"docstatus": 1, "grand_total": 100, "net_total": 100})
			cls.names.append(name)

	def setUp(self):
		self.core_priv, self.core_pub = pair()
		core_auth.set_keys("adapter-t-1", pair()[0], "core-t-1", self.core_pub, "http://core.invalid:8080")
		# verifying a token commits its id (so a replay is caught even if the request later fails); a test must not commit its fixtures
		commit = mock.patch.object(frappe.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)

	def tearDown(self):
		frappe.set_user("Administrator")

	def service_token(self, user=None, caps=("snapshot:read",)):
		return forge(
			self.core_priv, user or f"sarathi-core@{frappe.local.site}", frappe.local.site, caps=caps
		)

	def test_paging_returns_every_invoice_once_each_with_an_aggregate_version(self):
		seen, after = [], None
		while True:
			res = snapshot.page("invoice", after, 7)
			seen += res["rows"]
			after = res["next"]
			if not after:
				break
		mine = [r for r in seen if r["aggregate_name"] in self.names]
		self.assertEqual(sorted(r["aggregate_name"] for r in mine), sorted(self.names))
		self.assertEqual(len({r["aggregate_name"] for r in seen}), len(seen), "no row twice across pages")
		self.assertTrue(
			all(isinstance(r["aggregate_version"], int) and r["aggregate_version"] >= 1 for r in seen)
		)
		self.assertTrue(all(r["payload"]["grand_total"] and "doctype" not in r["payload"] for r in mine))

	def test_a_document_keeps_its_version_and_the_next_event_is_higher(self):
		from sarathi_erp_adapter import outbox

		name = self.names[0]
		v = outbox.current_version("invoice", name)
		self.assertEqual(outbox.current_version("invoice", name), v, "reading does not move the counter")
		self.assertEqual(outbox.next_version("invoice", name), v + 1)
		frappe.db.rollback()

	def test_an_unknown_type_and_a_huge_page_are_handled(self):
		with self.assertRaises(frappe.ValidationError):
			snapshot.page("nope", None, 10)
		self.assertLessEqual(len(snapshot.page("invoice", None, 100000)["rows"]), 500)

	def test_only_the_core_service_token_opens_the_reads(self):
		with mock.patch.object(core_auth, "bearer", return_value=self.service_token()):
			snapshot._guard()
		for token in (
			self.service_token(user="asha@example.com"),
			self.service_token(caps=("forecasting:read",)),
			"garbage",
		):
			with (
				mock.patch.object(core_auth, "bearer", return_value=token),
				self.assertRaises(frappe.PermissionError),
			):
				snapshot._guard()

	def test_reconciliation_is_clean_when_core_agrees_and_reports_exactly_one_missing_document(self):
		erp = reconcile.erp_totals()
		with mock.patch.object(reconcile, "core_totals", return_value=erp):
			self.assertEqual(reconcile.run(), "Clean")
		short = {
			"invoice": {
				"count": erp["invoice"]["count"] - 1,
				"total": str(Decimal(erp["invoice"]["total"]) - 100),
			}
		}
		with mock.patch.object(reconcile, "core_totals", return_value=short):
			self.assertEqual(reconcile.run(), "Differs")
		last = frappe.get_last_doc("Sarathi Reconciliation Report")
		self.assertEqual(
			json.loads(last.differences),
			[
				f"invoice: count ERP {erp['invoice']['count']}, Core {erp['invoice']['count'] - 1}",
				f"invoice: total ERP {erp['invoice']['total']}, Core {Decimal(erp['invoice']['total']) - 100}",
			],
		)
		self.assertTrue(
			frappe.db.exists("Error Log", {"method": ["like", "Sarathi reconciliation differs%"]})
		)

	def test_a_core_that_cannot_be_asked_is_an_error_report_not_a_crash(self):
		with mock.patch.object(reconcile, "core_totals", side_effect=RuntimeError("Core answered 503")):
			self.assertEqual(reconcile.run(), "Error")
		self.assertEqual(frappe.get_last_doc("Sarathi Reconciliation Report").error, "Core answered 503")

	def test_totals_include_both_sales_and_purchase_invoices(self):
		from sarathi_erp_adapter import totals

		self.assertEqual(totals.doctypes_for("invoice"), ("Sales Invoice", "Purchase Invoice"))

	def test_snapshot_pages_across_sales_and_purchase_invoices_without_duplicates(self):
		from sarathi_erp_adapter import totals

		fake_docs = {
			"Sales Invoice": [
				frappe._dict(
					doctype="Sales Invoice",
					name="SINV-1",
					docstatus=1,
					customer="C1",
					posting_date="2026-12-21",
					currency="INR",
					net_total=100,
					total_taxes_and_charges=0,
					grand_total=100,
					outstanding_amount=100,
					status="Unpaid",
					is_return=0,
					items=[frappe._dict(item_code="I1", qty=1, uom="Nos", rate=100, amount=100)],
				),
			],
			"Purchase Invoice": [
				frappe._dict(
					doctype="Purchase Invoice",
					name="PINV-1",
					docstatus=1,
					supplier="S1",
					posting_date="2026-12-21",
					currency="INR",
					net_total=50,
					total_taxes_and_charges=0,
					grand_total=50,
					outstanding_amount=50,
					status="Unpaid",
					is_return=0,
					items=[frappe._dict(item_code="I1", qty=1, uom="Nos", rate=50, amount=50)],
				),
			],
		}
		for docs in fake_docs.values():
			for d in docs:
				d.as_dict = lambda d=d: dict(d)

		def fake_get_all(doctype, filters=None, pluck=None, order_by=None, limit=None):
			names = [d.name for d in fake_docs.get(doctype, [])]
			after = (filters or {}).get("name", [None, None])[1]
			if after:
				names = [n for n in names if n > after]
			return names[:limit]

		def fake_get_doc(doctype, name):
			return next(d for d in fake_docs[doctype] if d.name == name)

		with (
			mock.patch.object(totals, "doctypes_for", return_value=("Sales Invoice", "Purchase Invoice")),
			mock.patch.object(frappe, "get_all", side_effect=fake_get_all),
			mock.patch.object(frappe, "get_doc", side_effect=fake_get_doc),
		):
			p1 = snapshot.page("invoice", None, 1)
			self.assertEqual([r["aggregate_name"] for r in p1["rows"]], ["SINV-1"])
			self.assertEqual(p1["rows"][0]["payload"]["kind"], "sales")
			self.assertTrue(p1["next"])
			p2 = snapshot.page("invoice", p1["next"], 1)
			self.assertEqual([r["aggregate_name"] for r in p2["rows"]], ["PINV-1"])
			self.assertEqual(p2["rows"][0]["payload"]["kind"], "purchase")
			self.assertIsNone(p2["next"])
