# SPDX-License-Identifier: GPL-3.0-only
"""Scoped fixtures and idempotent roles (story P1-10, architecture section 4.3).
Run: bench --site <site> run-tests --app sarathi_erp_adapter"""

import json
import shutil
from pathlib import Path
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

APP = "sarathi_erp_adapter"
FIXTURE_DOCTYPES = (
	"Workflow",
	"Workflow State",
	"Workflow Action Master",
	"Print Format",
	"Report",
	"Workspace",
)
ROLE = "Sarathi Automation"


class TestScopedFixtures(IntegrationTestCase):
	def test_hooks_export_exactly_the_sarathi_document_types(self):
		fixtures = frappe.get_hooks("fixtures", app_name=APP)
		self.assertEqual(tuple(f["dt"] for f in fixtures), FIXTURE_DOCTYPES)

	def test_every_fixture_is_an_explicit_name_list_and_every_name_starts_with_sarathi(self):
		from sarathi_erp_adapter import fixture_names

		for fixture in frappe.get_hooks("fixtures", app_name=APP):
			filters = fixture["filters"]
			self.assertEqual(len(filters), 1, fixture["dt"])
			field, operator, names = filters[0]
			self.assertEqual(
				(field, operator), ("name", "in"), "no LIKE and no other filter: explicit names only"
			)
			self.assertIsInstance(names, list)
			for name in names:
				self.assertTrue(name.startswith("Sarathi"), (fixture["dt"], name))
		self.assertEqual(set(fixture_names.FIXTURE_NAMES), set(FIXTURE_DOCTYPES))

	def test_a_name_that_does_not_start_with_sarathi_is_refused(self):
		from sarathi_erp_adapter import fixture_names

		with self.assertRaises(ValueError):
			fixture_names.build({"Print Format": ["Customer Own Format"]})
		with self.assertRaises(ValueError):
			fixture_names.build({"Print Format": ["Sarathi%"]})
		with self.assertRaises(ValueError):
			fixture_names.build({"DocType": ["Sarathi X"]})

	def test_export_fixtures_writes_only_the_listed_names_and_never_customer_records(self):
		from frappe.utils.fixtures import export_fixtures

		from sarathi_erp_adapter import fixture_names

		for name in ("Sarathi Test Format", "Customer Own Format"):
			frappe.get_doc(
				{
					"doctype": "Print Format",
					"name": name,
					"doc_type": "ToDo",
					"module": "Core",
					"custom_format": 1,
					"html": "<p>x</p>",
					"standard": "No",
				}
			).insert()
		listed = fixture_names.build({"Print Format": ["Sarathi Test Format"]})
		fixtures_dir = Path(frappe.get_app_path(APP, "fixtures"))
		existed = fixtures_dir.exists()
		# export_fixtures writes into the app's own folder, which holds the shipped fixtures: keep every file as it was.
		saved = {f: f.read_bytes() for f in fixtures_dir.iterdir()} if existed else {}
		real = frappe.get_hooks

		def fake(hook=None, *args, **kwargs):
			return listed if hook == "fixtures" else real(hook, *args, **kwargs)

		try:
			with mock.patch("frappe.get_hooks", side_effect=fake):
				export_fixtures(APP)
			exported = json.loads((fixtures_dir / "print_format.json").read_text())
		finally:
			if not existed:
				shutil.rmtree(fixtures_dir, ignore_errors=True)
			else:
				for f in fixtures_dir.iterdir():
					if f not in saved:
						f.unlink()
				for f, content in saved.items():
					f.write_bytes(content)
		self.assertEqual({f: f.read_bytes() for f in fixtures_dir.iterdir()} if existed else {}, saved)
		self.assertEqual([d["name"] for d in exported], ["Sarathi Test Format"])


class TestRoles(IntegrationTestCase):
	def setUp(self):
		from sarathi_erp_adapter import roles

		roles.apply()

	def test_the_automation_role_exists_without_desk_access_and_without_permissions(self):
		role = frappe.get_doc("Role", ROLE)
		self.assertEqual((role.desk_access, role.disabled), (0, 0))
		# Least privilege: the role has no permissions of its own; the only ones are the grants service_user.GRANTS lists, as Custom DocPerm.
		from sarathi_erp_adapter import service_user

		self.assertEqual(frappe.db.count("DocPerm", {"role": ROLE}), 0)
		rows = frappe.get_all(
			"Custom DocPerm",
			{"role": ROLE},
			["parent", "read", "write", "create", "delete", "submit", "cancel", "amend"],
		)
		self.assertEqual({r.parent for r in rows}, set(service_user.GRANTS))
		for r in rows:
			given = {
				right
				for right in ("read", "write", "create", "delete", "submit", "cancel", "amend")
				if r[right]
			}
			self.assertEqual(given, set(service_user.GRANTS[r.parent]))

	def test_applying_twice_changes_nothing(self):
		from sarathi_erp_adapter import roles

		before = frappe.db.get_value("Role", ROLE, "modified")
		roles.apply()
		roles.apply()
		self.assertEqual(frappe.db.get_value("Role", ROLE, "modified"), before)
		self.assertEqual(frappe.db.count("Role", {"name": ROLE}), 1)

	def test_migrate_restores_a_role_that_was_deleted_or_changed(self):
		from sarathi_erp_adapter import install

		frappe.db.set_value("Role", ROLE, {"desk_access": 1, "disabled": 1})
		install.after_migrate()
		role = frappe.get_doc("Role", ROLE)
		self.assertEqual((role.desk_access, role.disabled), (0, 0))
		frappe.delete_doc("Role", ROLE, force=True)
		install.after_install()
		self.assertTrue(frappe.db.exists("Role", ROLE))
