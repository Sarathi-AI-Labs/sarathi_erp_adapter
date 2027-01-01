# SPDX-License-Identifier: GPL-3.0-only
"""The account owner chooses which of their staff use which app (story P9-09)."""

import frappe
from frappe.apps import get_apps

from sarathi_erp_adapter import client_apps as ca
from sarathi_erp_adapter import modules_state as ms
from sarathi_erp_adapter import my_modules as mm
from sarathi_erp_adapter import my_teams as mt
from sarathi_erp_adapter import staff_apps as sa
from sarathi_erp_adapter.tests.test_client_apps import Hosted
from sarathi_erp_adapter.tests.test_my_modules import OTHER, OWNER, user

STAFF = "p909.staff@example.com"


class TestStaffApps(Hosted):
	def setUp(self):
		self.really = ms.states()  # before Hosted puts its own in place
		super().setUp()
		self.states = dict(self.really)
		frappe.set_user("Administrator")
		user(STAFF, "Projects User")
		doc = frappe.get_doc("User", STAFF)
		doc.role_profiles = []  # what the test before this one left
		doc.remove_roles(*(r.role for r in doc.roles if r.role != "Projects User"))
		frappe.set_user(OWNER)
		self.here = [k for k, state in self.states.items() if state == ms.ON and sa.ROLES.get(k)]

	def roles(self) -> set[str]:
		return set(frappe.get_all("Has Role", {"parent": STAFF, "parenttype": "User"}, pluck="role"))

	def row(self, name=STAFF) -> dict:
		return next(p for p in sa.people() if p["user"] == name)

	def test_every_role_is_an_ordinary_one_and_exists_where_its_app_is(self):
		self.assertEqual(set(sa.ROLES), set(ms.MODULES))
		for key, state in self.states.items():
			for role in sa.ROLES[key]:
				self.assertNotIn(role, {"System Manager", mm.ROLE, *sa.OPENS_TOO[key]})
				self.assertFalse(role.endswith(("Manager", "Admin")), role)
			if state == ms.ON:
				for role in (*sa.ROLES[key], *sa.OPENS_TOO[key]):
					self.assertTrue(frappe.db.exists("Role", role), role)

	def test_a_tick_gives_the_app_and_taking_it_off_takes_it_away(self):
		tiles = {k: ms.MODULES[k].app for k in self.here if k != "telephony"}  # Calling has no tile
		for key in self.here:
			with self.subTest(key):
				frappe.set_user(OWNER)
				self.assertFalse(self.row()["apps"][key]["on"])
				self.assertTrue(sa.set_app(STAFF, key, 1)["apps"][key]["on"])
				self.assertTrue(set(sa.ROLES[key]) <= self.roles())
				frappe.set_user(STAFF)
				if key in tiles:
					self.assertIn(tiles[key], [t["name"] for t in get_apps()])
					self.assertIn(key, [a["key"] for a in ca.overview()])
				frappe.set_user(OWNER)
				self.assertFalse(sa.set_app(STAFF, key, 0)["apps"][key]["on"])
				self.assertEqual(self.roles(), {"Projects User"})  # given by hand, and still there
				frappe.set_user(STAFF)
				self.assertNotIn(key, [a["key"] for a in ca.overview()])

	def test_twice_is_once(self):
		for key in self.here[:1]:
			for on in (1, 1, 0, 0):
				self.assertEqual(sa.set_app(STAFF, key, on)["apps"][key]["on"], bool(on))

	def test_customer_support_makes_an_agent_that_can_be_given_tickets(self):
		if "helpdesk" not in self.here:
			self.skipTest("this site has no Customer Support")
		for on in (1, 0, 1):
			sa.set_app(STAFF, "helpdesk", on)
			self.assertEqual(frappe.db.get_value("HD Agent", {"user": STAFF}, "is_active"), on)
			self.assertEqual(self.row()["apps"]["helpdesk"]["on"], bool(on))

	def test_an_app_that_a_bigger_role_opens_is_not_shown_as_taken_away(self):
		"""Or the page would say that somebody is out who is not."""
		for key in self.here:
			if not sa.OPENS_TOO[key]:
				continue
			frappe.set_user("Administrator")
			frappe.get_doc("User", STAFF).add_roles(sa.OPENS_TOO[key][0])
			frappe.set_user(OWNER)
			self.assertEqual(self.row()["apps"][key], {"on": True, "because": sa.OPENS_TOO[key][0]})
			with self.assertRaisesRegex(frappe.ValidationError, sa.OPENS_TOO[key][0]):
				sa.set_app(STAFF, key, 0)
			frappe.set_user("Administrator")
			frappe.get_doc("User", STAFF).remove_roles(sa.OPENS_TOO[key][0])

	def test_an_app_the_client_does_not_have_cannot_be_given(self):
		self.states["crm"] = ms.REMOVED
		for key in ("crm", "games", "", "whatsapp"):  # WhatsApp has no role for ordinary staff
			with self.assertRaises(frappe.ValidationError):
				sa.set_app(STAFF, key, 1)
		self.assertNotIn("crm", self.row()["apps"])
		self.assertEqual(self.roles(), {"Projects User"})

	def test_the_owner_stays_owner_and_nobody_touches_administrator(self):
		listed = [p["user"] for p in sa.people()]
		self.assertIn(OWNER, listed)
		self.assertFalse({"Administrator", "Guest"} & set(listed))
		for key in self.here[:1]:
			for name in ("Administrator", "Guest", "nobody@example.com"):
				with self.assertRaises(frappe.ValidationError):
					sa.set_app(name, key, 1)
			for on in (1, 0):
				sa.set_app(OWNER, key, on)
		self.assertIn(mm.ROLE, frappe.get_roles(OWNER))

	def test_the_login_that_core_works_with_is_not_a_person(self):
		frappe.set_user("Administrator")
		frappe.get_doc("User", STAFF).add_roles("Sarathi Automation")
		frappe.set_user(OWNER)
		self.assertNotIn(STAFF, [p["user"] for p in sa.people()])
		for key in self.here[:1]:
			with self.assertRaises(frappe.ValidationError):
				sa.set_app(STAFF, key, 1)

	def test_only_the_owner_on_a_server_of_sarathi(self):
		key = next(iter(self.here), "hr_payroll")
		frappe.set_user(OTHER)  # a System Manager
		for call in (sa.people, lambda: sa.set_app(STAFF, key, 1)):
			with self.assertRaises(frappe.PermissionError):
				call()
		frappe.set_user(OWNER)
		frappe.conf["sarathi_hosted"] = 0
		for call in (sa.people, lambda: sa.set_app(STAFF, key, 1)):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_a_change_needs_post(self):
		self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[sa.set_app], ("POST",))

	def test_a_role_profile_is_not_silently_stronger_than_the_tick(self):
		if not self.here:
			self.skipTest("this site has none of these apps")
		frappe.set_user("Administrator")
		profile = frappe.get_doc(
			{"doctype": "Role Profile", "role_profile": "P909", "roles": [{"role": "Projects User"}]}
		).insert(ignore_if_duplicate=True)
		doc = frappe.get_doc("User", STAFF)
		doc.append("role_profiles", {"role_profile": profile.name})
		doc.save()
		frappe.set_user(OWNER)
		with self.assertRaisesRegex(frappe.ValidationError, "P909"):
			sa.set_app(STAFF, self.here[0], 1)

	def test_an_app_that_a_team_gives_is_not_taken_away_behind_my_teams(self):
		"""The team would give it back at the next update, and nobody would know."""
		if "hr_payroll" not in self.here:
			self.skipTest("this site has no Frappe HR")
		mt.set_team(STAFF, "hr", "Work")
		with self.assertRaisesRegex(frappe.ValidationError, "My Teams"):
			sa.set_app(STAFF, "hr_payroll", 0)
		self.assertIn("HR User", self.roles())
		mt.set_team(STAFF, "hr", "View")  # a team that only looks does not give the app
		sa.set_app(STAFF, "hr_payroll", 1)
		self.assertFalse(sa.set_app(STAFF, "hr_payroll", 0)["apps"]["hr_payroll"]["on"])
		mt.set_team(STAFF, "hr", None)
		self.assertEqual(self.roles(), {"Projects User"})
