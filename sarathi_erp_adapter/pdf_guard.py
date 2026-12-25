# SPDX-License-Identifier: GPL-3.0-only
"""One Chromium PDF at a time per web process (issue 153).

Frappe v16 keeps one ChromePDFGenerator per process and `get_chrome_pdf` stops Chromium when its own render ends, unless another
browser is registered. With Gunicorn's four threads per worker, a thread that has just taken the generator can find Chromium stopped
under it by a thread that finished, and fails with ConnectionRefusedError (1 request in 107 in the P1-23 load run). We cannot change
Frappe, so `frappe.utils.print_format.download_pdf` is overridden through `override_whitelisted_methods` (a documented hook): the
override calls the original, but takes a per-process lock first when the PDF is made by Chromium. PlutoPrint renders are held too, because Frappe's PlutoPrint
falls back to Chromium at run time (barcodes, scripts, grids, page ranges, PlutoPrint missing) and the request cannot tell which
happens; other generators run together. The multi-document download is held the same way. Background workers run one job at a time and need no lock.
"""

import threading

import frappe

_CHROMIUM = threading.Lock()


def uses_chromium(print_format: str | None, pdf_generator: str | None) -> bool:
	"""True when this request may be rendered by Chromium: asked for, else the print format's setting, else Print Settings'. PlutoPrint
	counts, because Frappe falls back from it to Chromium for prints it cannot render."""
	chosen = pdf_generator
	if not chosen and print_format and frappe.db.exists("Print Format", print_format):
		chosen = frappe.db.get_value("Print Format", print_format, "pdf_generator")
	if not chosen:
		chosen = frappe.db.get_single_value("Print Settings", "pdf_generator")
	return str(chosen or "").lower() in ("chrome", "plutoprint")


def run_serialised(call, chromium: bool):
	"""Run `call()`; Chromium renders one at a time in this process."""
	if not chromium:
		return call()
	with _CHROMIUM:
		return call()


@frappe.whitelist(allow_guest=True)
def download_pdf(**kwargs):
	from frappe.utils import print_format

	kwargs.pop(
		"cmd", None
	)  # Frappe puts the method path in form_dict; the original function does not take it

	chromium = uses_chromium(kwargs.get("format"), kwargs.get("pdf_generator"))
	return run_serialised(lambda: print_format.download_pdf(**kwargs), chromium)


@frappe.whitelist()  # GET too: Frappe's list view opens it with one, though 16.68.0 allows only POST on its own function
def download_multi_pdf(**kwargs):
	from frappe.utils import print_format

	kwargs.pop("cmd", None)
	chromium = uses_chromium(kwargs.get("format"), None)
	return run_serialised(lambda: print_format.download_multi_pdf(**kwargs), chromium)
