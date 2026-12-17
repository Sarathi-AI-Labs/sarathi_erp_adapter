# SPDX-License-Identifier: GPL-3.0-only
"""The shipped Print Format fixture matches its sources and stays within PlutoPrint's limits (story P1-14)."""

import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "sarathi_erp_adapter"
FIXTURE = PKG / "fixtures" / "print_format.json"


def load(name, path):
	spec = importlib.util.spec_from_file_location(name, path)
	module = importlib.util.module_from_spec(spec)
	sys.modules[name] = module
	spec.loader.exec_module(module)
	return module


pf = load("print_formats_src", PKG / "print_formats" / "__init__.py")
fixture_names = load("fixture_names_src", PKG / "fixture_names.py")


def test_fixture_matches_the_sources():
	assert json.loads(FIXTURE.read_text()) == pf.records(), "run: python -m sarathi_erp_adapter.print_formats"


def test_every_format_is_a_listed_sarathi_fixture():
	assert sorted(pf.FORMATS) == sorted(fixture_names.FIXTURE_NAMES["Print Format"])
	assert sorted(pf.FORMATS) == ["Sarathi Credit Note", "Sarathi Sales Invoice (GST)"]


def test_each_format_stores_its_renderer():
	for record in pf.records():
		assert record["pdf_generator"] in ("PlutoPrint", "chrome"), record["name"]
		assert record["pdf_generator"] == pf.FORMATS[record["name"]]["renderer"]


def test_no_template_uses_what_plutoprint_cannot_render():
	for record in pf.records():
		if record["pdf_generator"] != "PlutoPrint":
			continue
		source = record["html"] + record["css"]
		assert "<script" not in source.lower(), record["name"]
		assert not re.search(r"display\s*:\s*(inline-)?grid", source), record["name"]
		assert "data-barcode-value" not in source, record["name"]


def test_the_records_are_sales_invoice_jinja_formats_owned_by_the_adapter():
	for record in pf.records():
		assert record["doctype"] == "Print Format"
		assert record["doc_type"] == "Sales Invoice"
		assert (record["module"], record["standard"], record["custom_format"]) == (
			"Sarathi ERP Adapter",
			"No",
			1,
		)
		assert record["print_format_type"] == "Jinja"
	credit = next(r for r in pf.records() if r["name"] == "Sarathi Credit Note")
	assert credit["absolute_value"] == 1, "return amounts print as positive numbers"
