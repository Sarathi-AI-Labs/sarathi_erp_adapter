# SPDX-License-Identifier: GPL-3.0-only
"""Which engine draws a PDF, on the site that runs these tests (story P1-19).

PlutoPrint has no linux/aarch64 wheel, so on a development bench every format falls back to Chromium; on the released
image (linux/amd64) PlutoPrint is installed. These tests detect which case they are in. The image test sets
SARATHI_REQUIRE_PLUTOPRINT=1, so there a missing PlutoPrint fails instead of skipping.
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_renderers"""

import importlib.util
import io
import os
import re
import unittest

import frappe
from frappe.tests import IntegrationTestCase
from pypdf import PdfReader

from sarathi_erp_adapter.tests import gst_data

PLUTOPRINT = importlib.util.find_spec("plutoprint") is not None
REQUIRED = os.environ.get("SARATHI_REQUIRE_PLUTOPRINT") == "1"
INVOICE = "Sarathi Sales Invoice (GST)"
DEVANAGARI_NAME = "विद्युत ट्रांसफार्मर"
MARK = "Sarathi renderer check"
TABLE = f"<table><tr><td>{MARK}</td><td>{{{{ doc.name }}}}</td></tr></table>"
GRID = f'<div style="display: grid; grid-template-columns: 1fr 1fr"><div>{MARK}</div><div>{{{{ doc.name }}}}</div></div>'


def pdf(data: bytes) -> tuple[str, str]:
	"""(producer, text) of a PDF."""
	reader = PdfReader(io.BytesIO(data))
	producer = str((reader.metadata or {}).get("/Producer", ""))
	return producer, " ".join(page.extract_text() or "" for page in reader.pages)


def needs_plutoprint(test):
	"""Skip without PlutoPrint, unless the run requires it (the image test): then the test runs, and fails."""
	if PLUTOPRINT or REQUIRED:
		return test
	return unittest.skip(
		"PlutoPrint is not installed here (no linux/aarch64 wheel); the image test runs this"
	)(test)


def make_format(name: str, html: str):
	fmt = frappe.get_doc(
		{
			"doctype": "Print Format",
			"name": name,
			"doc_type": "ToDo",
			"module": "Desk",
			"custom_format": 1,
			"print_format_type": "Jinja",
			"html": html,
			"pdf_generator": "PlutoPrint",
		}
	)
	fmt.insert(ignore_permissions=True)
	return fmt


class TestRendererSwitch(IntegrationTestCase):
	"""Frappe's switch from PlutoPrint to Chromium (architecture section 11.3a, rule 5), on this release."""

	def setUp(self):
		self.todo = frappe.get_doc({"doctype": "ToDo", "description": MARK}).insert(ignore_permissions=True)

	def print(self, fmt) -> tuple[str, str]:
		return pdf(frappe.get_print("ToDo", self.todo.name, print_format=fmt.name, as_pdf=True))

	def test_plutoprint_is_installed_where_the_run_requires_it(self):
		if not REQUIRED:
			self.skipTest("set SARATHI_REQUIRE_PLUTOPRINT=1 to require PlutoPrint (the image test does)")
		self.assertTrue(PLUTOPRINT, "PlutoPrint is not importable in this image")

	def test_a_plutoprint_format_with_css_grid_is_stored_and_printed_as_chromium(self):
		grid = make_format("Sarathi Test Grid", GRID)
		self.assertEqual(grid.pdf_generator, "chrome")
		producer, text = self.print(grid)
		self.assertRegex(producer, r"^Skia/PDF")
		self.assertIn(MARK, text)
		self.assertIn(self.todo.name, text)

	def test_a_clean_plutoprint_format_keeps_plutoprint_only_where_it_is_installed(self):
		clean = make_format("Sarathi Test Table", TABLE)
		self.assertEqual(clean.pdf_generator, "PlutoPrint" if PLUTOPRINT else "chrome")
		producer, text = self.print(clean)
		if PLUTOPRINT:
			self.assertRegex(producer, re.compile("cairo", re.I))
		else:
			self.assertRegex(producer, r"^Skia/PDF")
		self.assertIn(MARK, text)


class TestPlutoPrintText(IntegrationTestCase):
	"""PlutoPrint draws text only when fonts are in the image (found in P1-14): the Sarathi invoice must carry its words."""

	@needs_plutoprint
	def test_the_sarathi_invoice_drawn_by_plutoprint_carries_its_text(self):
		self.assertTrue(PLUTOPRINT, "PlutoPrint is not importable in this image")
		inv = gst_data.make_invoice()
		inv.items[0].item_name = DEVANAGARI_NAME  # printed only, not saved
		data = frappe.get_print(
			inv.doctype,
			inv.name,
			print_format=INVOICE,
			doc=inv,
			as_pdf=True,
			no_letterhead=1,
			pdf_generator="PlutoPrint",
		)
		producer, text = pdf(data)
		self.assertRegex(producer, re.compile("cairo", re.I))
		for needed in ("Tax Invoice", inv.name, gst_data.HSN, "Grand Total"):
			self.assertIn(needed, text)
		self.assertIn("₹", text)
		self.assertRegex(text, r"[ऀ-ॿ]{3,}", "no Devanagari text in the PDF (missing font?)")
