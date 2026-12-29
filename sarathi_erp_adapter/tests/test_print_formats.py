# SPDX-License-Identifier: GPL-3.0-only
"""Sarathi GST print formats render every particular a tax invoice and a credit note must carry (story P1-14).
Run: bench --site <site> run-tests --app sarathi_erp_adapter"""

import importlib.util
import re

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import formatdate

from sarathi_erp_adapter.tests import gst_data

INVOICE = "Sarathi Sales Invoice (GST)"
CREDIT = "Sarathi Credit Note"


def render(doc, fmt):
	return frappe.get_print(doc.doctype, doc.name, print_format=fmt, doc=doc, no_letterhead=1)


def text(html):
	"""The visible words of the printed document, without Frappe's page CSS and scripts."""
	html = re.sub(r"<(style|script)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
	return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


class TestTaxInvoice(IntegrationTestCase):
	def test_tax_invoice_shows_every_required_particular(self):
		inv = gst_data.make_invoice()
		out = text(render(inv, INVOICE))
		for needed in (
			"Tax Invoice",
			inv.name,
			formatdate(inv.posting_date),
			inv.company,
			gst_data.COMPANY_GSTIN,
			inv.customer_name,
			inv.billing_address_gstin,
			"Place of Supply",
			inv.place_of_supply,
			gst_data.HSN,
			inv.items[0].item_name,
			"Nos",
			"Taxable Value",
			inv.get_formatted("grand_total"),
			inv.in_words,
			"Tax payable on reverse charge: No",
			"Authorised Signatory",
		):
			self.assertIn(needed, out, needed)

	def test_intra_state_shows_cgst_and_sgst_not_igst(self):
		out = text(render(gst_data.make_invoice(intra_state=True), INVOICE))
		self.assertIn("CGST", out)
		self.assertIn("SGST", out)
		self.assertNotIn("IGST", out)

	def test_inter_state_shows_igst_not_cgst_or_sgst(self):
		out = text(render(gst_data.make_invoice(intra_state=False), INVOICE))
		self.assertIn("IGST", out)
		self.assertNotIn("CGST", out)
		self.assertNotIn("SGST", out)

	def test_an_unregistered_customer_prints_unregistered_and_no_empty_gstin(self):
		out = text(render(gst_data.make_invoice(registered=False), INVOICE))
		self.assertIn("GSTIN: Unregistered", out)
		self.assertNotRegex(out, r"GSTIN:\s*(Place|$|\|)")

	def test_forty_lines_render_and_totals_appear_once(self):
		out = text(render(gst_data.make_invoice(lines=40), INVOICE))
		self.assertEqual(out.count("Grand Total"), 1)
		self.assertEqual(out.count(gst_data.HSN), 40)

	def test_reverse_charge_yes_is_printed(self):
		out = text(render(gst_data.make_invoice(reverse_charge=True), INVOICE))
		self.assertIn("Tax payable on reverse charge: Yes", out)


class TestCreditNote(IntegrationTestCase):
	def test_credit_note_shows_every_required_particular(self):
		inv = gst_data.make_invoice()
		note = gst_data.make_credit_note(inv)
		out = text(render(note, CREDIT))
		for needed in (
			"Credit Note",
			note.name,
			formatdate(note.posting_date),
			inv.company,
			gst_data.COMPANY_GSTIN,
			note.customer_name,
			note.billing_address_gstin,
			"Against Invoice",
			inv.name,
			formatdate(inv.posting_date),
			gst_data.HSN,
			"Taxable Value",
			"CGST",
			"Authorised Signatory",
		):
			self.assertIn(needed, out, needed)
		self.assertNotIn("Tax Invoice", out)

	def test_credit_note_amounts_are_positive(self):
		note = gst_data.make_credit_note(gst_data.make_invoice())
		self.assertLess(note.grand_total, 0, "ERPNext stores a return with negative amounts")
		out = text(render(note, CREDIT))
		self.assertIn(frappe.utils.fmt_money(abs(note.grand_total), currency=note.currency), out)
		self.assertNotRegex(out, r"-\s*₹|₹\s*-|\(-")


class TestRenderer(IntegrationTestCase):
	def test_both_formats_exist_after_migrate_with_their_renderer(self):
		from sarathi_erp_adapter.print_formats import FORMATS

		installed = importlib.util.find_spec("plutoprint") is not None
		for name, spec in FORMATS.items():
			stored = frappe.db.get_value("Print Format", name, "pdf_generator")
			self.assertEqual(stored, spec["renderer"] if installed else "chrome", name)

	def test_frappe_picks_plutoprint_when_it_is_installed_else_chromium_and_the_template_adds_no_blocker(
		self,
	):
		from frappe.utils.pdf_generator.pluto import plutoprint_blockers
		from frappe.utils.print_utils import resolve_pdf_generator

		for name in (INVOICE, CREDIT):
			fmt = frappe.get_doc("Print Format", name)
			fmt.pdf_generator = "PlutoPrint"
			if importlib.util.find_spec("plutoprint"):
				self.assertEqual(plutoprint_blockers(fmt), [])
				self.assertEqual(resolve_pdf_generator(fmt), "PlutoPrint")
			else:
				self.assertEqual(plutoprint_blockers(fmt), ["PlutoPrint is not installed on this server"])
				self.assertEqual(resolve_pdf_generator(fmt), "chrome")

	def test_a_pdf_is_produced_for_each_format(self):
		inv = gst_data.make_invoice()
		note = gst_data.make_credit_note(inv)
		for doc, fmt in ((inv, INVOICE), (note, CREDIT)):
			pdf = frappe.get_print(doc.doctype, doc.name, print_format=fmt, doc=doc, as_pdf=True)
			self.assertTrue(pdf.startswith(b"%PDF"), fmt)

	def test_migrate_restores_an_edited_format(self):
		from frappe.utils.fixtures import sync_fixtures

		frappe.db.set_value("Print Format", CREDIT, "html", "EDITED")
		sync_fixtures("sarathi_erp_adapter")
		self.assertIn("Credit Note", frappe.db.get_value("Print Format", CREDIT, "html"))


class TestNoDuplicateParticulars(IntegrationTestCase):
	def test_each_gstin_is_printed_once_even_though_the_address_block_carries_it_too(self):
		inv = gst_data.make_invoice()
		note = gst_data.make_credit_note(inv)
		for doc, fmt in ((inv, INVOICE), (note, CREDIT)):
			out = text(render(doc, fmt))
			self.assertEqual(out.count(gst_data.COMPANY_GSTIN), 1, fmt)
			self.assertEqual(out.count(doc.billing_address_gstin), 1, fmt)


class TestLetterHead(IntegrationTestCase):
	"""Found in P1-15: a company's letter head (its logo) never printed on the Sarathi formats."""

	def setUp(self):
		self.letter_head = frappe.get_doc(
			{
				"doctype": "Letter Head",
				"letter_head_name": f"Sarathi Test Letter Head {frappe.generate_hash(length=6)}",
				"source": "HTML",
				"content": "<p>Sarathi Test Header {{ doc.name }}</p>",
				"footer_source": "HTML",
				"footer": "<p>Sarathi Test Footer</p>",
			}
		).insert(ignore_permissions=True)

	def rendered(self, doc, fmt, **kwargs):
		return text(frappe.get_print(doc.doctype, doc.name, print_format=fmt, doc=doc, **kwargs))

	def test_the_chosen_letter_head_and_footer_print_on_both_formats(self):
		inv = gst_data.make_invoice()
		note = gst_data.make_credit_note(inv)
		for doc, fmt in ((inv, INVOICE), (note, CREDIT)):
			out = self.rendered(doc, fmt, letterhead=self.letter_head.name, no_letterhead=0)
			self.assertIn(f"Sarathi Test Header {doc.name}", out, fmt)
			self.assertIn("Sarathi Test Footer", out, fmt)
			self.assertLess(out.index("Sarathi Test Header"), out.index("Authorised Signatory"), fmt)

	def test_no_letterhead_leaves_it_out(self):
		inv = gst_data.make_invoice()
		out = self.rendered(inv, INVOICE, letterhead=self.letter_head.name, no_letterhead=1)
		self.assertNotIn("Sarathi Test Header", out)
		self.assertNotIn("Sarathi Test Footer", out)
