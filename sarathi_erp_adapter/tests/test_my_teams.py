# SPDX-License-Identifier: GPL-3.0-only
"""The account owner gives people their teams (P10-04). Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_my_teams"""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import my_teams, teams
from sarathi_erp_adapter.tests.test_dashboard_access import call, person

BOSS, ANNA = "p10.boss@example.com", "p10.anna@example.com"
PATH = "sarathi_erp_adapter.my_teams."


def roles_of(user: str) -> set[str]:
	return set(frappe.get_all("Has Role", {"parent": user, "parenttype": "User"}, pluck="role"))


def limits_of(user: str) -> set[tuple]:
	rows = frappe.get_all("User Permission", {"user": user}, ["allow", "for_value"])
	return {(row.allow, row.for_value) for row in rows}


class TestMyTeams(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete("Sarathi Team Member")
		frappe.db.delete("User Permission", {"user": ANNA})
		person(BOSS, "Sarathi Account Owner")
		frappe.db.delete("User Role Profile", {"parent": ANNA})
		person(ANNA, "Projects User")
		frappe.db.set_value("User", ANNA, "default_workspace", None)

	def tearDown(self):
		frappe.set_user("Administrator")

	def give(self, team: str, level: str | None, user: str = ANNA, by: str = BOSS):
		return call(PATH + "set_team", by, user=user, team=team, level=level)

	def test_only_the_account_owner_may_use_it(self):
		for name, args in (
			("people", {}),
			("set_team", {"user": ANNA, "team": "stock", "level": "View"}),
			("set_payroll", {"user": ANNA, "on": 1}),
			("set_limit", {"user": ANNA, "doctype": "Company", "names": "[]"}),
		):
			with self.subTest(method=name):
				self.assertRaises(frappe.PermissionError, call, PATH + name, ANNA, **args)
		self.assertEqual(roles_of(ANNA), {"Projects User"})

	def test_giving_changing_and_taking_away(self):
		self.give("stock", "Work")
		self.assertEqual(roles_of(ANNA), {"Projects User", "Sarathi Stock View", "Stock User"})
		self.give("stock", "View")
		self.assertEqual(roles_of(ANNA), {"Projects User", "Sarathi Stock View"})
		self.give("marketing", "View")
		self.give("stock", None)
		self.assertEqual(roles_of(ANNA), {"Projects User", "Sarathi Marketing View"})

	def test_a_role_given_by_hand_stays(self):
		frappe.get_doc("User", ANNA).add_roles("Stock User")
		self.give("stock", "Work")
		self.give("stock", None)
		self.assertEqual(roles_of(ANNA), {"Projects User", "Stock User"})

	def test_a_role_that_another_team_needs_stays(self):
		self.give("owner", "View")
		self.give("stock", "Work")
		self.give("stock", None)
		self.assertIn("Sarathi Stock View", roles_of(ANNA))
		self.assertNotIn("Stock User", roles_of(ANNA))
		self.give("owner", None)
		self.assertEqual(roles_of(ANNA), {"Projects User"})

	def test_what_cannot_be_given(self):
		disabled = person("p10.gone@example.com", "Projects User")
		frappe.db.set_value("User", disabled, "enabled", 0)
		for team, level, user in (
			("sales", "View", ANNA),
			("stock", "Admin", ANNA),
			("owner", "Work", ANNA),
			("stock", "View", "Administrator"),
			("stock", "View", "Guest"),
			("stock", "View", disabled),
			("stock", "View", "nobody@example.com"),
		):
			with self.subTest(team=team, level=level, user=user):
				self.assertRaises(frappe.ValidationError, self.give, team, level, user)

	def test_a_person_with_a_role_profile_is_refused(self):
		"""Frappe takes away every role that is not in the profile, so a team would vanish without a word."""
		profile = frappe.get_doc(
			{"doctype": "Role Profile", "role_profile": "P10 profile", "roles": [{"role": "Projects User"}]}
		).insert()
		user = frappe.get_doc("User", ANNA)
		user.append("role_profiles", {"role_profile": profile.name})
		user.save()
		self.assertRaisesRegex(frappe.ValidationError, "role profile", self.give, "stock", "View")

	def test_payroll_is_a_tick_of_its_own(self):
		if "hr" not in teams.available():
			self.assertRaises(frappe.ValidationError, call, PATH + "set_payroll", BOSS, user=ANNA, on=1)
			return
		self.give("owner", "View")
		self.assertNotIn(teams.PAYROLL, roles_of(ANNA))
		call(PATH + "set_payroll", BOSS, user=ANNA, on=1)
		self.assertIn(teams.PAYROLL, roles_of(ANNA))
		call(PATH + "set_payroll", BOSS, user=ANNA, on=0)
		self.assertNotIn(teams.PAYROLL, roles_of(ANNA))

	def test_limits_are_added_and_only_ours_are_taken_away(self):
		names = frappe.get_all("Warehouse", {"is_group": 0}, pluck="name", limit=3)
		by_hand = {"doctype": "User Permission", "user": ANNA, "allow": "Warehouse", "for_value": names[0]}
		frappe.get_doc(by_hand).insert()
		limit = lambda *w: call(  # noqa: E731
			PATH + "set_limit", BOSS, user=ANNA, doctype="Warehouse", names=frappe.as_json(list(w))
		)
		limit(names[0], names[1])
		self.assertEqual(limits_of(ANNA), {("Warehouse", names[0]), ("Warehouse", names[1])})
		limit(names[2])
		self.assertEqual(limits_of(ANNA), {("Warehouse", names[0]), ("Warehouse", names[2])})
		limit()
		self.assertEqual(limits_of(ANNA), {("Warehouse", names[0])})
		self.assertRaises(frappe.ValidationError, limit, "No such warehouse")
		self.assertRaises(
			frappe.ValidationError, call, PATH + "set_limit", BOSS, user=ANNA, doctype="User", names="[]"
		)

	def test_a_limit_for_one_kind_of_record_is_not_taken_for_a_whole_one(self):
		name = frappe.get_all("Warehouse", {"is_group": 0}, pluck="name", limit=1)[0]
		row = {"doctype": "User Permission", "user": ANNA, "allow": "Warehouse", "for_value": name}
		frappe.get_doc({**row, "apply_to_all_doctypes": 0, "applicable_for": "Stock Entry"}).insert()
		listed = lambda: next(p for p in call(PATH + "people", BOSS)["people"] if p["user"] == ANNA)["limits"]  # noqa: E731
		self.assertEqual(listed(), {})
		call(PATH + "set_limit", BOSS, user=ANNA, doctype="Warehouse", names=frappe.as_json([name]))
		self.assertEqual(listed(), {"Warehouse": [name]})
		call(PATH + "set_limit", BOSS, user=ANNA, doctype="Warehouse", names="[]")
		left = frappe.get_all("User Permission", {"user": ANNA}, pluck="applicable_for")
		self.assertEqual(left, ["Stock Entry"], "what was given by hand stays")

	def test_those_who_look_after_the_system_cannot_be_limited(self):
		for role in ("System Manager", "Sarathi Support"):
			with self.subTest(role=role):
				helper = person("p10.helper@example.com", role)
				self.assertRaises(
					frappe.ValidationError,
					call,
					PATH + "set_limit",
					BOSS,
					user=helper,
					doctype="Warehouse",
					names="[]",
				)

	def test_one_person_who_cannot_be_saved_does_not_stop_an_update(self):
		other = person("p10.zoe@example.com", "Projects User")
		self.give("marketing", "View")
		self.give("marketing", "View", other)
		role = teams.TEAMS["marketing"].view_role
		for user in (ANNA, other):
			frappe.db.delete("Has Role", {"parent": user, "role": role})
			frappe.db.set_value("Sarathi Team Member", user, "roles_given", "[]")
		real = my_teams._sync

		def sync(member):
			if member.user == ANNA:
				raise frappe.ValidationError("no such language")
			return real(member)

		with patch.object(my_teams, "_sync", sync):
			my_teams.apply()
		self.assertIn(role, roles_of(other))

	def test_the_list_shows_people_their_teams_and_other_access(self):
		self.give("stock", "Work")
		answer = call(PATH + "people", BOSS)
		anna = next(p for p in answer["people"] if p["user"] == ANNA)
		self.assertEqual(anna["teams"], {"stock": "Work"})
		self.assertEqual(anna["other_roles"], ["Projects User"])
		self.assertNotIn("Administrator", [p["user"] for p in answer["people"]])
		self.assertEqual([t["key"] for t in answer["teams"]], teams.available())

	def test_a_new_person_without_any_access_can_get_a_first_team(self):
		"""Frappe calls a login without roles a website user, as it does a customer's login to the portal."""
		new, portal = person("p10.new@example.com"), person("p10.portal@example.com", "Customer")
		listed = lambda: [p["user"] for p in call(PATH + "people", BOSS)["people"]]  # noqa: E731
		self.assertIn(new, listed())
		self.assertNotIn(portal, listed())
		self.assertRaises(frappe.ValidationError, self.give, "stock", "View", portal)
		self.give("stock", "View", new)
		self.assertEqual(frappe.db.get_value("User", new, "user_type"), "System User")
		self.give("stock", None, new)
		self.assertIn(new, listed(), "still there after the last team is taken away")

	def test_the_first_page_follows_the_teams_unless_the_person_chose_one(self):
		page = lambda: frappe.db.get_value("User", ANNA, "default_workspace")  # noqa: E731
		self.give("marketing", "View")
		self.assertEqual(page(), my_teams.page_of("marketing"))
		self.give("stock", "View")
		self.assertEqual(page(), my_teams.page_of("stock"))
		self.give("stock", None)
		self.give("marketing", None)
		self.assertFalse(page())
		own = frappe.get_all("Workspace", {"public": 1, "name": ("not like", "Sarathi%")}, pluck="name")[0]
		frappe.db.set_value("User", ANNA, "default_workspace", own)
		self.give("stock", "View")
		self.assertEqual(page(), own)

	def test_an_update_gives_the_owner_a_team_that_came_with_a_new_app(self):
		self.give("owner", "View")
		user = frappe.get_doc("User", ANNA)
		user.remove_roles("Sarathi Marketing View")
		my_teams.apply()
		self.assertIn("Sarathi Marketing View", roles_of(ANNA))

	def test_a_deleted_person_leaves_nothing_behind(self):
		user = person("p10.leaves@example.com", "Projects User")
		self.give("stock", "View", user)
		frappe.delete_doc("User", user)
		self.assertFalse(frappe.db.exists("Sarathi Team Member", user))
