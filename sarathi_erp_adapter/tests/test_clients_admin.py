# SPDX-License-Identifier: GPL-3.0-only
"""The admin site's records (story P9-10): who may ask, what is refused, what the server's helper is given, and that nobody can
change the history or work without two-step login."""

from contextlib import contextmanager
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from sarathi_erp_adapter import clients_admin as ca

OPERATOR, OTHER = "p910.operator@example.com", "p910.other@example.com"
SITE = "abc.example.com"
WORDS = {
	"address": SITE,
	"customer": "ABC Traders",
	"abbr": "ABT",
	"owner_name": "Asha Rao",
	"owner_email": "asha@example.com",
	"plan": "lite",
	"apps": ["whatsapp"],
}


@contextmanager
def setting(**values):
	old = {k: frappe.conf.get(k) for k in values}
	frappe.conf.update(values)
	try:
		yield
	finally:
		frappe.conf.update(old)


def user(email: str, *roles: str) -> None:
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "P910", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
	frappe.get_doc("User", email).add_roles(*roles)


class AdminSite(IntegrationTestCase):
	def setUp(self):
		user(OPERATOR, ca.ROLE)
		user(OTHER, "System Manager")
		for doctype in (ca.ACTION, ca.CLIENT):
			frappe.db.delete(doctype)
		on = setting(sarathi_admin_site=1)
		on.__enter__()
		self.addCleanup(on.__exit__, None, None, None)
		p = patch.object(ca, "two_step_is_on", return_value=True)
		p.start()
		self.addCleanup(p.stop)
		frappe.set_user(OPERATOR)
		self.addCleanup(frappe.set_user, "Administrator")

	def create(self, **words) -> str:
		return ca.create(**{**WORDS, **words})["name"]

	def active(self, **words) -> str:
		name = self.create(**words)
		ca.started(name)
		ca.finished(name, ok=True)
		return words.get("address", SITE)

	def status(self, name: str) -> str:
		return frappe.db.get_value(ca.ACTION, name, "status")

	def client(self, field: str, address: str = SITE):
		return frappe.db.get_value(ca.CLIENT, address, field)


class TestWhoMayAsk(AdminSite):
	def calls(self):
		return (
			ca.overview,
			lambda: ca.create(**WORDS),
			lambda: ca.ask(SITE, "suspend"),
			lambda: ca.approve("x"),
			lambda: ca.decline("x"),
			lambda: ca.cancel("x"),
		)

	def helper_calls(self):
		return (
			ca.due,
			lambda: ca.started("x"),
			lambda: ca.finished("x", True),
			lambda: ca.collect(SITE, [], {}),
		)

	def test_every_call_is_refused_on_any_other_site_also_for_administrator(self):
		for who in (OPERATOR, "Administrator"):
			frappe.set_user(who)
			for off in (None, 0, "0"):
				with setting(sarathi_admin_site=off):
					for call in (*self.calls(), *self.helper_calls()):
						with self.assertRaises(frappe.PermissionError):
							call()
		self.assertEqual(frappe.db.count(ca.ACTION), 0)

	def test_only_a_named_operator_may_ask(self):
		for who in (OTHER, "Administrator", "Guest"):
			frappe.set_user(who)
			for call in self.calls():
				with self.assertRaises(frappe.PermissionError):
					call()

	def test_the_helpers_calls_are_not_reachable_over_the_web(self):
		for f in (ca.due, ca.started, ca.finished, ca.collect, ca.apply):
			self.assertNotIn(f, frappe.whitelisted)

	def test_nothing_can_be_asked_while_two_step_login_is_off(self):
		with patch.object(ca, "two_step_is_on", return_value=False):
			for call in self.calls():
				with self.assertRaisesRegex(frappe.PermissionError, "[Tt]wo-step"):
					call()


class TestAsking(AdminSite):
	def test_a_new_client_is_recorded_with_who_and_when(self):
		name = self.create()
		row = frappe.get_doc(ca.ACTION, name)
		self.assertEqual(
			(row.client, row.action, row.status, row.asked_by), (SITE, "create", "Waiting", OPERATOR)
		)
		self.assertTrue(row.run_at)
		self.assertEqual((self.client("status"), self.client("apps")), ("Waiting", "whatsapp"))

	def test_a_bad_address_email_plan_or_app_is_refused_at_once_with_a_reason(self):
		for field, bad, reason in (
			("address", "ABC.example.com", "address"),
			("address", "abc", "address"),
			("address", "a b.example.com", "address"),
			("address", "-abc.example.com", "address"),
			("address", "abc.example.com\n", "address"),
			("address", "https://abc.example.com", "address"),
			("address", "myerpnext.example.com", "trademark"),
			("owner_email", "asha", "email"),
			("owner_email", "a@example.com, b@example.com", "email"),
			("customer", "<b>ABC</b>", "name"),
			("customer", " ", "name"),
			("abbr", "TOOLONG", "short name"),
			("owner_name", "", "owner"),
			("plan", "gold", "plan"),
			("apps", ["payroll"], "app"),
			("apps", "whatsapp", "app"),
		):
			with self.subTest(field=field, bad=bad):
				with self.assertRaisesRegex(frappe.ValidationError, f"(?i){reason}"):
					self.create(**{field: bad})
		self.assertEqual(frappe.db.count(ca.CLIENT), 0)

	def test_the_admin_sites_own_address_and_a_used_one_are_refused(self):
		self.active()
		with self.assertRaisesRegex(frappe.ValidationError, "used"):
			self.create(customer="Other")
		with patch.object(frappe.local, "site", "admin.example.com"):
			with self.assertRaisesRegex(frappe.ValidationError, "used"):
				self.create(address="admin.example.com")

	def test_customer_support_brings_calling(self):
		self.create(apps=["helpdesk"])
		self.assertEqual(self.client("apps"), "helpdesk,telephony")

	def test_a_failed_creation_can_be_asked_again_with_better_words(self):
		name = self.create()
		ca.started(name)
		self.assertEqual(self.client("status"), "Creating")
		ca.finished(name, ok=False, message="the address does not point at this server")
		self.assertEqual(self.client("status"), "Failed")
		self.create(owner_name="Asha K Rao")
		self.assertEqual((self.client("status"), self.client("owner_name")), ("Waiting", "Asha K Rao"))
		self.assertEqual(frappe.db.count(ca.ACTION), 2)

	def test_one_open_action_per_client_but_clients_do_not_wait_for_each_other(self):
		self.active()
		self.active(address="def.example.com")
		ca.ask(SITE, "app-on", "crm")
		with self.assertRaisesRegex(frappe.ValidationError, "not finished"):
			ca.ask(SITE, "suspend")
		ca.ask("def.example.com", "suspend")

	def test_an_action_that_does_not_fit_the_client_is_refused(self):
		self.active()
		for action, app in (
			("resume", None),
			("app-on", "whatsapp"),
			("app-off", "crm"),
			("app-on", None),
			("app-on", "nonsense"),
			("suspend", "crm"),
			("drop", None),
			("create", None),
		):
			with self.subTest(action=action, app=app), self.assertRaises(frappe.ValidationError):
				ca.ask(SITE, action, app)
		with self.assertRaises(frappe.ValidationError):
			ca.ask("nobody.example.com", "suspend")

	def test_calling_stays_while_customer_support_needs_it(self):
		self.active(apps=["helpdesk"])
		with self.assertRaisesRegex(frappe.ValidationError, "Customer Support"):
			ca.ask(SITE, "app-off", "telephony")

	def test_a_suspended_client_can_only_be_resumed(self):
		self.active()
		name = ca.ask(SITE, "suspend")["name"]
		ca.started(name)
		ca.finished(name, ok=True)
		self.assertEqual(self.client("status"), "Suspended")
		with self.assertRaises(frappe.ValidationError):
			ca.ask(SITE, "app-on", "crm")
		name = ca.ask(SITE, "resume")["name"]
		ca.finished(name, ok=True)
		self.assertEqual(self.client("status"), "Active")

	def test_a_finished_app_change_shows_on_the_client_and_a_failed_one_does_not(self):
		self.active()
		name = ca.ask(SITE, "app-on", "helpdesk")["name"]
		ca.finished(name, ok=False, message="x")
		self.assertEqual(self.client("apps"), "whatsapp")
		self.assertEqual(self.client("status"), "Active")
		ca.finished(ca.ask(SITE, "app-on", "helpdesk")["name"], ok=True)
		self.assertEqual(self.client("apps"), "whatsapp,helpdesk,telephony")
		ca.finished(ca.ask(SITE, "app-off", "whatsapp")["name"], ok=True)
		self.assertEqual(self.client("apps"), "helpdesk,telephony")

	def test_a_time_in_the_past_is_refused_and_a_waiting_action_can_be_cancelled(self):
		self.active()
		with self.assertRaisesRegex(frappe.ValidationError, "future"):
			ca.ask(SITE, "app-on", "crm", str(add_to_date(now_datetime(), hours=-1)))
		name = ca.ask(SITE, "app-on", "crm", str(add_to_date(now_datetime(), hours=1)))["name"]
		ca.cancel(name)
		self.assertEqual(self.status(name), "Cancelled")
		name = ca.ask(SITE, "suspend")["name"]
		ca.started(name)
		with self.assertRaises(frappe.ValidationError):
			ca.cancel(name)

	def test_a_new_client_cancelled_before_it_began_leaves_the_list_but_not_the_history(self):
		ca.cancel(self.create())
		out = ca.overview()
		self.assertEqual(out["clients"], [])
		self.assertEqual([h["status"] for h in out["history"]], ["Cancelled"])
		self.create()  # the address is free again


class TestWaiting(AdminSite):
	def test_the_server_says_whether_an_action_waits_for_a_later_time(self):
		"""Not the browser: its clock can be behind, and "now" would then look like an appointment."""
		self.active()
		name = ca.ask(SITE, "suspend")["name"]
		self.assertIs(ca.overview()["clients"][0]["open"]["later"], False)
		ca.cancel(name)
		ca.ask(SITE, "app-on", "crm", str(add_to_date(now_datetime(), hours=2)))
		self.assertIs(ca.overview()["clients"][0]["open"]["later"], True)


class TestPlanMadeOfAnApp(AdminSite):
	def test_hr_is_on_from_the_start_on_its_own_plan_and_cannot_be_switched_off(self):
		ca.create(**{**WORDS, "plan": "hr", "apps": ["whatsapp"]})
		due = ca.due()
		self.assertEqual((due["plan"], due["addons"]), ("hr", ["hr_payroll", "whatsapp"]))
		ca.finished(due["name"], True)
		self.assertEqual(ca.overview()["plan_apps"]["hr"], ["hr_payroll"])
		with self.assertRaisesRegex(frappe.ValidationError, "part of the plan Frappe HR"):
			ca.ask(SITE, "app-off", "hr_payroll")
		ca.ask(SITE, "app-off", "whatsapp")

	def test_on_the_other_plans_hr_is_an_app_like_any_other(self):
		self.active(apps=["hr_payroll"])
		ca.ask(SITE, "app-off", "hr_payroll")


class TestHistory(AdminSite):
	def test_nobody_can_add_change_or_delete_a_record_by_hand(self):
		name = self.create()
		for who in (OPERATOR, OTHER, "Administrator"):
			frappe.set_user(who)
			for doctype, record, field in ((ca.ACTION, name, "message"), (ca.CLIENT, SITE, "customer")):
				with self.subTest(who=who, doctype=doctype):
					doc = frappe.get_doc(doctype, record)
					doc.set(field, "changed")
					with self.assertRaises(frappe.PermissionError):
						doc.save()
					with self.assertRaises(frappe.PermissionError):
						frappe.delete_doc(doctype, record)
					with self.assertRaises(frappe.PermissionError):
						frappe.rename_doc(doctype, record, "other", force=True)
			with self.assertRaises(frappe.PermissionError):
				frappe.get_doc(
					{
						"doctype": ca.ACTION,
						"client": SITE,
						"action": "suspend",
						"status": "Waiting",
						"flags": {"x": 1},
					}
				).insert()
		self.assertEqual(self.client("customer"), "ABC Traders")

	def test_an_operator_reads_and_other_people_do_not(self):
		self.create()
		self.assertTrue(frappe.has_permission(ca.CLIENT, "read"))
		self.assertFalse(frappe.has_permission(ca.CLIENT, "write"))
		frappe.set_user(OTHER)
		self.assertFalse(frappe.has_permission(ca.CLIENT, "read"))
		self.assertFalse(frappe.has_permission(ca.ACTION, "read"))


class TestHelper(AdminSite):
	def test_it_gets_all_it_needs_to_make_a_client(self):
		name = self.create(apps=["helpdesk"])
		self.assertEqual(
			ca.due(),
			{
				"name": name,
				"client": SITE,
				"action": "create",
				"app": "",
				"status": "Waiting",
				"customer": "ABC Traders",
				"plan": "lite",
				"addons": ["helpdesk", "telephony"],
				"company": {
					"name": "ABC Traders",
					"abbr": "ABT",
					"owner_name": "Asha Rao",
					"owner_email": "asha@example.com",
				},
			},
		)

	def test_the_welcome_action_says_who_the_owner_is(self):
		ca.ask(self.active(), "welcome")
		self.assertEqual(ca.due()["owner_email"], WORDS["owner_email"])

	def test_a_cut_off_action_comes_first_then_the_oldest_that_is_due(self):
		self.active()
		self.active(address="def.example.com")
		self.active(address="ghi.example.com")
		self.assertIsNone(ca.due())
		ca.ask("ghi.example.com", "app-on", "crm", str(add_to_date(now_datetime(), hours=1)))
		self.assertIsNone(ca.due())
		first = ca.ask(SITE, "app-on", "crm")["name"]
		second = ca.ask("def.example.com", "suspend")["name"]
		self.assertEqual((ca.due()["name"], ca.due()["app"]), (first, "crm"))
		ca.started(second)
		self.assertEqual((ca.due()["name"], ca.due()["status"]), (second, "Running"))

	def test_the_message_is_cut_and_kept_as_text(self):
		name = self.create()
		ca.finished(name, ok=False, message="x" * 900, seconds=12)
		row = frappe.get_doc(ca.ACTION, name)
		self.assertEqual((len(row.message), row.seconds, row.status), (500, 12, "Failed"))

	def test_facts_from_the_server_are_shown(self):
		self.active()
		ca.collect(
			SITE, [], {"apps": ["crm"], "last_backup": "2027-01-01 02:00:00", "disk_used": 5 * 1024**3}
		)
		self.assertEqual(self.client("apps"), "crm")
		self.assertEqual(self.client("disk_used_mb"), 5120)
		self.assertEqual(str(self.client("last_backup")), "2027-01-01 02:00:00")

	def test_facts_do_not_overtake_an_action_that_is_not_finished(self):
		self.active()
		ca.started(ca.ask(SITE, "suspend")["name"])
		ca.collect(SITE, [], {"status": "Suspended", "apps": []})
		self.assertEqual((self.client("status"), self.client("apps")), ("Active", "whatsapp"))

	def test_a_client_keeps_its_history_when_its_address_changes(self):
		self.active()
		ca.ask(SITE, "suspend")
		new = "erp.abc-traders.com"
		ca.collect(new, [], {"customer": "ABC Traders", "plan": "lite"}, before=["k7m2q9xd.example", SITE])
		self.assertEqual(frappe.get_all(ca.CLIENT, pluck="name"), [new])
		self.assertEqual(self.client("address", new), new)
		self.assertEqual(self.client("owner_email", new), WORDS["owner_email"])
		self.assertEqual(set(frappe.get_all(ca.ACTION, pluck="client")), {new})
		self.assertEqual(ca.due()["client"], new)
		ca.collect(new, [], {}, before=[SITE])  # again: nothing to do
		self.assertEqual(frappe.db.count(ca.CLIENT), 1)

	def test_a_client_made_on_the_command_line_joins_the_list(self):
		ca.collect("cmd.example.com", [], {"customer": "Cmd", "plan": "lite", "apps": [], "status": "Active"})
		self.assertEqual(self.client("status", "cmd.example.com"), "Active")
		with self.assertRaises(frappe.ValidationError):
			ca.collect("other.example.com", [], {})


class TestClientsRequests(AdminSite):
	def request(self, name="r1", app="crm", asked_by="Asha Rao"):
		return {"name": name, "app": app, "asked_by": asked_by}

	def test_a_request_waits_for_an_operator_and_is_not_given_to_the_helper(self):
		self.active()
		ca.collect(SITE, [self.request()], {})
		ca.collect(SITE, [self.request()], {})  # seen again a minute later
		out = ca.overview()["requests"]
		self.assertEqual([(r["client"], r["app"], r["asked_by"]) for r in out], [(SITE, "crm", "Asha Rao")])
		self.assertIsNone(ca.due())
		ca.approve(out[0]["name"])
		self.assertEqual((ca.due()["action"], ca.due()["app"]), ("app-on", "crm"))
		self.assertEqual(frappe.db.get_value(ca.ACTION, out[0]["name"], "decided_by"), OPERATOR)
		self.assertEqual(ca.overview()["requests"], [])

	def test_a_declined_request_goes_back_to_the_client_and_does_not_return(self):
		self.active()
		ca.collect(SITE, [self.request()], {})
		ca.decline(ca.overview()["requests"][0]["name"])
		self.assertEqual(ca.collect(SITE, [self.request()], {}), {"declined": ["r1"]})
		self.assertEqual(ca.overview()["requests"], [])

	def test_a_request_the_client_took_back_disappears(self):
		self.active()
		ca.collect(SITE, [self.request()], {})
		ca.collect(SITE, [], {})
		self.assertEqual(ca.overview()["requests"], [])
		self.assertEqual(frappe.db.get_value(ca.ACTION, {"client_request": "r1"}, "status"), "Withdrawn")

	def test_what_a_client_sends_is_only_ever_short_text_about_a_known_app(self):
		self.active()
		bad = [
			self.request(app="rm -rf"),
			self.request(app="whatsapp"),  # has it already
			self.request(name={"a": 1}),
			"text",
			None,
		]
		ca.collect(SITE, bad, {})
		self.assertEqual(ca.overview()["requests"], [])
		ca.collect(SITE, [self.request(asked_by="<script>" * 100)], {})
		self.assertLessEqual(len(ca.overview()["requests"][0]["asked_by"]), 140)
		self.assertNotIn("<", ca.overview()["requests"][0]["asked_by"])
		many = [self.request(name=f"m{i}") for i in range(500)]
		ca.collect(SITE, many, {})
		self.assertLessEqual(frappe.db.count(ca.ACTION, {"client": SITE}), ca.MOST_REQUESTS + 2)


class TestTwoStepLogin(IntegrationTestCase):
	def setUp(self):
		on = setting(sarathi_admin_site=1)
		on.__enter__()
		self.addCleanup(on.__exit__, None, None, None)
		p = patch.object(ca, "_end_all_sessions")
		self.ended = p.start()
		self.addCleanup(p.stop)
		self.turn_off()
		self.administrator_at("asha@team.example")

	def administrator_at(self, email: str):
		frappe.db.set_value("User", "Administrator", "email", email)

	def turn_off(self):
		for field, value in (
			("enable_two_factor_auth", 0),
			("login_with_email_link", 1),
			("two_factor_method", "Email"),
		):
			frappe.db.set_single_value("System Settings", field, value)
		frappe.db.set_value("Role", "All", "two_factor_auth", 0)
		frappe.clear_document_cache("System Settings", "System Settings")
		frappe.local.system_settings = None

	def mail(self, ready: bool):
		return patch.object(ca, "mail_is_ready", return_value=ready)

	def test_it_waits_for_email_because_the_first_code_is_sent_by_email(self):
		with self.mail(False):
			ca.apply()
		self.assertFalse(ca.two_step_is_on())
		self.ended.assert_not_called()

	def test_it_waits_until_the_administrator_has_an_address_that_reaches_somebody(self):
		"""Otherwise the code goes to Frappe's made-up address and the team is locked out of its own site."""
		for nobody in ("admin@example.com", "", None):
			self.administrator_at(nobody)
			with self.mail(True):
				ca.apply()
			self.assertFalse(ca.two_step_is_on())

	def test_the_administrators_address_switches_it_on(self):
		self.administrator_at("admin@example.com")
		with self.mail(True):
			administrator = frappe.get_doc("User", "Administrator")
			administrator.email = "asha@team.example"
			administrator.save(ignore_permissions=True)
		self.assertTrue(ca.two_step_is_on())

	def test_the_screen_says_what_is_missing(self):
		user(OPERATOR, ca.ROLE)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(OPERATOR)
		with self.mail(False), self.assertRaisesRegex(frappe.PermissionError, "email account"):
			ca.overview()
		self.administrator_at("admin@example.com")
		with (
			self.mail(True),
			self.assertRaisesRegex(frappe.PermissionError, "address of the user Administrator"),
		):
			ca.overview()

	def test_with_email_it_is_switched_on_for_everybody_and_all_sign_in_again(self):
		with self.mail(True):
			ca.apply()
			self.assertTrue(ca.two_step_is_on())
			ca.apply()
		self.ended.assert_not_called()  # only when the change is saved
		frappe.db.after_commit.run()
		self.ended.assert_called_once()
		self.assertEqual(frappe.db.get_single_value("System Settings", "login_with_email_link"), 0)
		from frappe.twofactor import should_run_2fa

		user(OPERATOR, ca.ROLE)
		for who in (OPERATOR, "Administrator"):
			self.assertTrue(should_run_2fa(who))

	def test_it_cannot_be_left_off(self):
		with self.mail(True):
			ca.apply()
		with self.mail(False):  # taking the email account away does not switch it off either
			settings = frappe.get_doc("System Settings")
			settings.enable_two_factor_auth = 0
			settings.login_with_email_link = 1
			settings.bypass_2fa_for_retricted_ip_users = 1
			settings.save(ignore_permissions=True)
			role = frappe.get_doc("Role", "All")
			role.two_factor_auth = 0
			role.save(ignore_permissions=True)
			self.assertTrue(ca.two_step_is_on())
			self.assertEqual(
				frappe.db.get_single_value("System Settings", "bypass_2fa_for_retricted_ip_users"), 0
			)

	def test_a_customers_own_site_keeps_its_choice(self):
		with setting(sarathi_admin_site=None), self.mail(True):
			ca.apply()
			settings = frappe.get_doc("System Settings")
			settings.enable_two_factor_auth = 0
			settings.save(ignore_permissions=True)
		self.assertFalse(frappe.db.get_single_value("System Settings", "enable_two_factor_auth"))


class TestSessionsEnd(IntegrationTestCase):
	def test_every_session_that_began_with_a_password_alone_is_ended(self):
		sessions = frappe.qb.DocType("Sessions")
		for who in ("Administrator", OPERATOR, "Guest"):
			frappe.qb.into(sessions).columns("sid", "user", "sessiondata", "lastupdate", "status").insert(
				f"p914-{who}", who, "{}", now_datetime(), "Active"
			).run()
		self.addCleanup(frappe.db.delete, "Sessions", {"sid": ("like", "p914-%")})
		ca._end_all_sessions()
		left = frappe.qb.from_(sessions).select(sessions.user).distinct().run(pluck=True)
		self.assertEqual([who for who in left if who != "Guest"], [])
		self.assertIn("Guest", left)
