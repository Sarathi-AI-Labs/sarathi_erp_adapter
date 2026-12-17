# SPDX-License-Identifier: GPL-3.0-only
"""Sarathi print formats, built from plain template files (story P1-14, architecture sections 4.3 and 11.3a).

The Jinja HTML and CSS here are the source. `records()` turns them into Print Format records and `write_fixture()` writes
`fixtures/print_format.json`, which Frappe imports on install and every migrate. A repository test fails if the committed
fixture differs from the sources, so after editing a template run:

    python -m sarathi_erp_adapter.print_formats

Each format stores its renderer (`pdf_generator`). PlutoPrint is the default; Frappe switches to Chromium by itself when
PlutoPrint is not installed or the template uses something it cannot render (JavaScript, CSS grid, barcodes), and a format
PlutoPrint renders wrongly is set to "chrome" here, with the reason.

This module imports nothing from Frappe, so the repository tests can run without a bench.
"""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "print_format.json"
CSS = "sarathi_gst.css"
MACROS = "_sarathi_gst_macros.html"  # shared by every format, put in front of each template

FORMATS: dict[str, dict] = {
	"Sarathi Sales Invoice (GST)": {"template": "sarathi_sales_invoice_gst.html", "renderer": "PlutoPrint"},
	"Sarathi Credit Note": {
		"template": "sarathi_credit_note.html",
		"renderer": "PlutoPrint",
		"absolute_value": 1,
	},
}


def records() -> list[dict]:
	css = (HERE / CSS).read_text()
	macros = (HERE / MACROS).read_text()
	return [
		{
			"doctype": "Print Format",
			"name": name,
			"doc_type": "Sales Invoice",
			"module": "Sarathi ERP Adapter",
			"standard": "No",
			"custom_format": 1,
			"disabled": 0,
			"print_format_type": "Jinja",
			"html": macros + (HERE / spec["template"]).read_text(),
			"css": css,
			"pdf_generator": spec["renderer"],
			"absolute_value": spec.get("absolute_value", 0),
			"paper_size": "A4",
		}
		for name, spec in sorted(FORMATS.items())
	]


def write_fixture(path: Path = FIXTURE) -> None:
	path.parent.mkdir(parents=True, exist_ok=True)
	path.write_text(json.dumps(records(), indent=1, ensure_ascii=False) + "\n")
