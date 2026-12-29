# SPDX-License-Identifier: GPL-3.0-only
"""Issue 153: Chromium PDFs do not overlap in one process; other generators are not held up. Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_pdf_guard"""

import threading
import time

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import pdf_guard


def overlap(chromium: bool) -> int:
	"""The most calls that were inside the render at the same moment, with four threads."""
	state = {"now": 0, "max": 0}
	gate = threading.Lock()

	def render():
		with gate:
			state["now"] += 1
			state["max"] = max(state["max"], state["now"])
		time.sleep(0.05)
		with gate:
			state["now"] -= 1

	threads = [threading.Thread(target=lambda: pdf_guard.run_serialised(render, chromium)) for _ in range(4)]
	[t.start() for t in threads]
	[t.join() for t in threads]
	return state["max"]


class TestPdfGuard(IntegrationTestCase):
	def test_chromium_renders_one_at_a_time_and_other_generators_run_together(self):
		self.assertEqual(overlap(True), 1)
		self.assertGreater(overlap(False), 1)

	def test_the_generator_is_read_from_the_request_then_the_format_then_print_settings(self):
		self.assertTrue(pdf_guard.uses_chromium(None, "chrome"))
		self.assertTrue(
			pdf_guard.uses_chromium(None, "PlutoPrint")
		)  # Frappe falls back from PlutoPrint to Chromium at run time
		self.assertFalse(pdf_guard.uses_chromium(None, "WeasyPrint"))
		saved = frappe.db.get_single_value("Print Settings", "pdf_generator")
		try:
			frappe.db.set_single_value("Print Settings", "pdf_generator", "chrome")
			self.assertTrue(pdf_guard.uses_chromium(None, None))
			frappe.db.set_single_value("Print Settings", "pdf_generator", "WeasyPrint")
			self.assertFalse(pdf_guard.uses_chromium(None, None))
		finally:
			frappe.db.set_single_value("Print Settings", "pdf_generator", saved)

	def test_the_override_is_registered_and_calls_the_original(self):
		self.assertEqual(
			frappe.get_hooks("override_whitelisted_methods")["frappe.utils.print_format.download_pdf"],
			["sarathi_erp_adapter.pdf_guard.download_pdf"],
		)
		from unittest import mock

		with mock.patch("frappe.utils.print_format.download_pdf", return_value="pdf") as original:
			# the way Frappe calls it: the whole form dict, which includes the method path as `cmd`
			self.assertEqual(
				pdf_guard.download_pdf(
					cmd="frappe.utils.print_format.download_pdf",
					doctype="Sales Invoice",
					name="X",
					pdf_generator="chrome",
				),
				"pdf",
			)
		original.assert_called_once_with(doctype="Sales Invoice", name="X", pdf_generator="chrome")

	def test_the_multi_document_download_is_held_too(self):
		self.assertEqual(
			frappe.get_hooks("override_whitelisted_methods")["frappe.utils.print_format.download_multi_pdf"],
			["sarathi_erp_adapter.pdf_guard.download_multi_pdf"],
		)
		from unittest import mock

		with (
			mock.patch("frappe.utils.print_format.download_multi_pdf", return_value="pdf") as original,
			mock.patch.object(pdf_guard, "uses_chromium", return_value=True),
		):
			self.assertEqual(
				pdf_guard.download_multi_pdf(cmd="x", doctype="Sales Invoice", name='["A"]'), "pdf"
			)
		original.assert_called_once_with(doctype="Sales Invoice", name='["A"]')

	def test_printing_several_documents_from_a_list_may_be_a_get(self):
		"""Frappe 16.68.0 allows only POST on its own function, but its list view still opens the PDF with a GET."""
		self.assertIn("GET", frappe.allowed_http_methods_for_whitelisted_func[pdf_guard.download_multi_pdf])
