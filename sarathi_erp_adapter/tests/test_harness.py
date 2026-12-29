# SPDX-License-Identifier: GPL-3.0-only
"""One passing bench test that proves the harness (story P1-06): the app is installed and its hooks follow the rules in
architecture sections 4.3 and 4.4. Run: bench --site <site> run-tests --app sarathi_erp_adapter"""

import importlib
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

APP = "sarathi_erp_adapter"


class TestHarness(IntegrationTestCase):
	def test_the_app_is_installed_on_the_site(self):
		self.assertIn(APP, frappe.get_installed_apps())

	def test_the_app_is_licensed_gpl_3(self):
		hooks = importlib.import_module(f"{APP}.hooks")
		self.assertTrue(hooks.app_license.lower().startswith("gpl-3.0"))

	def test_install_and_migrate_hooks_resolve_to_callables(self):
		for hook in ("after_install", "after_migrate"):
			dotted = frappe.get_hooks(hook, app_name=APP)
			self.assertEqual(len(dotted), 1, hook)
			self.assertTrue(callable(frappe.get_attr(dotted[0])), hook)

	def test_the_hooks_stay_inside_the_customisation_policy(self):
		# No class replacement without a decision record (section 4.3), and no UI scripts shipped as fixtures.
		# Replacing a class is allowed only with a written decision record in docs/decisions/ that names the DocType.
		records = Path(frappe.get_app_path(APP)).parent / "docs" / "decisions"
		text = "".join(f.read_text() for f in records.glob("*.md")) if records.is_dir() else ""
		for doctype in frappe.get_hooks("override_doctype_class", app_name=APP) or {}:
			self.assertIn(doctype, text, f"override_doctype_class for {doctype} needs a decision record")
		for name in ("Server Script", "Client Script"):
			for fixture in frappe.get_hooks("fixtures", app_name=APP):
				doctype = fixture["dt"] if isinstance(fixture, dict) else fixture
				self.assertNotEqual(doctype, name)
