# SPDX-License-Identifier: GPL-3.0-only
"""The apps page of a client on a hosting server (story P9-07): what is open, what is locked, and asking for an app."""

import json
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.tests.test_api import FrappeAPITestCase

from sarathi_erp_adapter import client_apps as ca
from sarathi_erp_adapter import modules_state as ms
from sarathi_erp_adapter import my_modules as mm
from sarathi_erp_adapter import updates as up
from sarathi_erp_adapter.tests.test_my_modules import OTHER, OWNER, STATES, user


class Hosted(IntegrationTestCase):
	def setUp(self):
		user(OWNER, mm.ROLE)
		user(OTHER, "System Manager")
		frappe.db.delete(mm.DOCTYPE)
		self.states = dict(STATES)
		for p in (
			patch.object(ms, "states", side_effect=lambda: dict(self.states)),
			patch.object(ms, "removed", side_effect=self.removed),
			patch.dict(frappe.conf, {"sarathi_hosted": 1}),
		):
			p.start()
			self.addCleanup(p.stop)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(OWNER)

	def removed(self) -> dict:
		return {k: {"places": {ms.MODULES[k].app: []}} for k, s in self.states.items() if s == ms.REMOVED}

	def states_now(self) -> dict:
		return {a["key"]: a["state"] for a in ca.overview()}


class TestTheAppsPage(Hosted):
	def test_the_owner_sees_open_and_locked_apps(self):
		found = self.states_now()
		self.assertEqual(
			{k: found[k] for k in ("hr_payroll", "helpdesk", "telephony")},
			dict.fromkeys(("hr_payroll", "helpdesk", "telephony"), "open"),
		)
		self.assertEqual(
			{k: found[k] for k in ("whatsapp", "crm", "raven")},
			dict.fromkeys(("whatsapp", "crm", "raven"), "locked"),
		)
		self.assertFalse([a for a in ca.overview() if a["state"] != "open" and a["route"]])

	def test_a_staff_member_never_receives_the_name_of_a_locked_app(self):
		frappe.set_user(OTHER)
		sent = json.dumps(ca.overview())
		bootinfo = frappe._dict(user=frappe._dict())
		ms.hide_from_boot(bootinfo)
		ca.boot_session(bootinfo)
		sent += json.dumps(bootinfo)
		for key in ("whatsapp", "crm", "raven"):
			self.assertNotIn(ms.MODULES[key].label, sent)
			self.assertNotIn(key, sent)

	def test_the_owner_is_told_at_the_address_of_an_app_that_was_switched_off(self):
		bootinfo = frappe._dict(user=frappe._dict())
		ms.hide_from_boot(bootinfo)
		ca.boot_session(bootinfo)
		self.assertEqual(bootinfo.sarathi_hosted, 1)
		if frappe.db.exists("Module Def", {"app_name": "whatsapp"}):
			self.assertIn("WhatsApp", bootinfo.sarathi_switched_off.values())

	def test_staff_see_an_open_app_only_when_they_may_use_it(self):
		frappe.set_user(OTHER)
		with patch.object(ca, "_tiles", return_value={"hrms": "/desk/people"}):
			self.assertEqual([a["key"] for a in ca.overview()], ["hr_payroll"])
		with patch.object(ca, "_tiles", return_value={}):
			self.assertEqual(ca.overview(), [])

	def test_asking_twice_gives_one_request(self):
		first, second = ca.ask("crm"), ca.ask("crm")
		self.assertEqual(first, second)
		self.assertEqual(frappe.db.count(mm.DOCTYPE), 1)
		self.assertEqual(self.states_now()["crm"], "asked")

	def test_two_apps_can_be_asked_for_at_the_same_time(self):
		ca.ask("crm")
		ca.ask("whatsapp")  # switched off, with its data kept: Sarathi decides about that too
		self.assertEqual({r["key"] for r in ca.asked()}, {"crm", "whatsapp"})
		self.assertIsNone(mm.due())  # neither is given to the server as a change to run

	def test_only_the_owner_asks_and_only_for_a_locked_app(self):
		for key in ("hr_payroll", "games", ""):
			with self.assertRaises(frappe.ValidationError):
				ca.ask(key)
		frappe.set_user(OTHER)
		with self.assertRaises(frappe.PermissionError):
			ca.ask("crm")
		self.assertEqual(frappe.db.count(mm.DOCTYPE), 0)

	def test_the_admin_screen_gets_what_it_needs_to_decide(self):
		ca.ask("crm")
		(row,) = ca.asked()
		self.assertEqual((row["key"], row["label"], row["by"]), ("crm", "Sales CRM", OWNER))
		self.assertTrue(row["name"] and row["at"])

	def test_the_admin_screen_gets_the_facts_in_one_call(self):
		ca.ask("crm")
		dump = Path(frappe.get_site_path("private", "backups", "20990101_000000-p912-database.sql.gz"))
		dump.parent.mkdir(parents=True, exist_ok=True)
		dump.write_bytes(b"x")
		self.addCleanup(dump.unlink)
		found = json.loads(json.dumps(ca.facts()))  # it goes to the server as text
		self.assertEqual([r["key"] for r in found["requests"]], ["crm"])
		self.assertEqual(found["apps"], ["hr_payroll", "helpdesk", "telephony"])
		self.assertGreater(found["disk_used"], 1024**2)
		self.assertEqual(found["backup_hours"], 0)
		age = frappe.utils.time_diff_in_seconds(frappe.utils.now(), found["last_backup"])
		self.assertTrue(-5 < age < 60, age)  # in this site's own time

	def test_the_owners_link_works_once_and_for_a_day(self):
		from frappe.core.doctype.user.user import _get_user_for_update_password as opens
		from frappe.utils import add_to_date, now_datetime

		frappe.set_user("Administrator")
		for lasts in (1200, 0):
			frappe.db.set_single_value("System Settings", "reset_password_link_expiry_duration", lasts)
			frappe.clear_document_cache("System Settings", "System Settings")
			frappe.local.system_settings = None
			found = ca.owner_link(OWNER.upper())
			self.assertEqual(found["email"], OWNER)
			key = found["link"].split("/update-password?key=")[1]
			self.assertNotIn(key, frappe.as_json(frappe.get_doc("User", OWNER).as_dict()))
			start = now_datetime()
			frappe.local.system_settings = None
			for hours, works in ((23, True), (25, False)):
				with patch(
					"frappe.core.doctype.user.user.now_datetime", return_value=add_to_date(start, hours=hours)
				):
					self.assertEqual(not opens(key, None).get("message"), works, (lasts, hours))
			again = ca.owner_link(OWNER)["link"]
			self.assertNotEqual(again, found["link"])
			self.assertTrue(opens(key, None).get("message"))  # the new one ends the old one

	def test_no_link_for_somebody_who_is_not_an_enabled_owner(self):
		frappe.set_user("Administrator")
		self.assertEqual(ca.owner_link(OTHER), {})
		self.assertEqual(ca.owner_link("Administrator"), {})
		self.assertEqual(ca.owner_link("nobody@example.com"), {})

	def test_an_answer_reaches_the_owner_once(self):
		for ok, status, state in ((False, mm.DECLINED, "locked"), (True, mm.DONE, "open")):
			ca.ask("crm")
			name = ca.asked()[0]["name"]
			if ok:
				self.states["crm"] = ms.ON
			ca.answered(name, ok, "Calls are not in your contract")
			ca.answered(name, ok, "again")
			self.assertEqual(frappe.db.get_value(mm.DOCTYPE, name, "status"), status)
			notes = frappe.get_all(
				"Notification Log", {"for_user": OWNER, "document_name": name}, ["subject", "email_content"]
			)
			self.assertEqual(len(notes), 1)
			self.assertIn("Sales CRM", notes[0].subject)
			self.assertIn("Calls are not in your contract", notes[0].email_content)
			self.assertEqual((ca.asked(), self.states_now()["crm"]), ([], state))

	def test_an_app_that_was_added_by_a_command_closes_its_request(self):
		ca.ask("crm")
		self.states["crm"] = ms.ON
		self.assertEqual(ca.asked(), [])
		self.assertEqual(frappe.db.get_value(mm.DOCTYPE, {"module": "crm"}, "status"), mm.DONE)

	def test_the_helpers_functions_are_not_reachable_over_the_web(self):
		for function in (ca.asked, ca.answered):
			self.assertNotIn(function, frappe.whitelisted)


class TestAClientChangesNothing(Hosted):
	def test_no_app_change_and_no_update_can_be_chosen(self):
		for call in (
			mm.overview,
			lambda: mm.request_change("hr_payroll", "Remove"),
			lambda: mm.request_change("crm", "Add"),
			lambda: mm.cancel("x"),
			up.overview,
			lambda: up.choose("v2027.01.0"),
			lambda: up.later("v2027.01.0"),
			lambda: up.block_days("2027-01-10", "2027-01-11"),
			lambda: up.unblock_days("x"),
			lambda: up.set_quiet_hour(3),
		):
			with self.assertRaisesRegex(frappe.PermissionError, "Sarathi"):
				call()
		self.assertEqual(frappe.db.count(mm.DOCTYPE), 0)

	def test_every_function_that_the_web_can_call_is_in_the_list_above(self):
		"""A new one must be refused too."""
		for module, names in (
			(mm, {"overview", "request_change", "cancel"}),
			(up, {"overview", "choose", "later", "block_days", "unblock_days", "set_quiet_hour"}),
		):
			web = {f.__name__ for f in frappe.whitelisted if f.__module__ == module.__name__}
			self.assertEqual(web, names)

	def test_elsewhere_there_is_no_apps_page_and_the_owner_decides(self):
		frappe.conf["sarathi_hosted"] = 0
		self.assertTrue(mm.overview()["modules"])
		up.overview()
		for call in (ca.overview, lambda: ca.ask("crm")):
			with self.assertRaises(frappe.PermissionError):
				call()
		self.assertFalse(mm.SwitchedOffPage("crm").can_render())  # never added: "not found", as before

	def test_the_menu_has_the_entries_of_its_kind_of_server(self):
		frappe.set_user("Administrator")
		mm.apply()
		rows = {r.route: r.condition for r in frappe.get_single("Navbar Settings").settings_dropdown}
		self.assertIn("!frappe.boot.sarathi_hosted", rows["/desk/my-modules"])
		self.assertIn("!frappe.boot.sarathi_hosted", rows["/desk/sarathi-updates"])
		self.assertEqual(rows["/desk/sarathi-apps"], "frappe.boot.sarathi_hosted")
		self.assertEqual(rows["/desk/my-teams"], mm.OWNER_ONLY)  # on both kinds
		self.assertFalse(mm.apply())  # nothing to change the second time

	def test_the_side_menu_and_search_offer_only_the_pages_that_work_here(self):
		def offered():
			from frappe.boot import get_bootinfo

			frappe.clear_cache(user=OWNER)
			boot = json.dumps(get_bootinfo(), default=str)
			return {p for p in ("my-modules", "sarathi-updates", "sarathi-apps") if f'"{p}"' in boot}

		self.assertEqual(offered(), {"sarathi-apps"})
		frappe.conf["sarathi_hosted"] = 0
		self.assertEqual(offered(), {"my-modules", "sarathi-updates"})


class TestTheAddressOfALockedApp(Hosted):
	def test_it_says_so_with_a_way_back_and_without_the_name(self):
		for path in ("crm/leads", "raven"):  # never added
			page = mm.SwitchedOffPage(path)
			self.assertTrue(page.can_render())
			frappe.set_user(OTHER)
			html = page.render().get_data(as_text=True)
			self.assertIn("not part of your subscription", html)
			self.assertIn("href='/desk/sarathi-apps'", html)
			self.assertNotIn("Sales CRM", html)
			self.assertNotIn("Team Chat", html)
		self.assertFalse(mm.SwitchedOffPage("helpdesk").can_render())  # it is open


# Each app on its own: every way in is shut
# -----------------------------------------
# One record type, one method that the web can call, and the address people type.
WAYS = {
	"hr_payroll": ("Salary Slip", "hrms.api.get_current_user_info", "hrms"),
	"whatsapp": ("WA Message", "whatsapp.whatsapp.api.utils.get_logs", None),
	"crm": ("CRM Lead", "crm.api.session.get_users", "crm"),
	"helpdesk": ("HD Ticket", "helpdesk.api.config.get_config", "helpdesk"),
	"telephony": ("TP Call Log", "telephony.api.is_call_integration_enabled", None),
	"raven": ("Raven Message", "raven.api.raven_users.get_list", "raven"),
}
EVERYBODY = "p907.everything@example.com"


class TestALockedAppIsShut(FrappeAPITestCase):
	"""With a real app list, by a person with every role and with an API key that was made before."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		user(
			EVERYBODY,
			*frappe.get_all(
				"Role", {"disabled": 0, "name": ("not in", ("Administrator", "Guest", "All"))}, pluck="name"
			),
		)
		person = frappe.get_doc("User", EVERYBODY)
		person.api_key, secret = frappe.generate_hash(length=15), frappe.generate_hash(length=15)
		person.api_secret = secret
		person.save(ignore_permissions=True)
		frappe.db.commit()  # the requests come on a connection of their own
		cls.headers = {"Authorization": f"token {person.api_key}:{secret}"}

	def ask(self, path, **params):
		import frappe.tests.test_api as api

		with patch.object(api, "authorization_token", self.headers["Authorization"].removeprefix("token ")):
			return self.TEST_CLIENT and self.get(path, params, headers=self.headers)

	def shut(self, key):
		doctype, method, address = WAYS[key]
		with self.subTest(app=key, state=ms.states()[key]):
			listed = self.ask(self.resource(doctype))
			self.assertTrue(
				listed.status_code >= 400 or listed.json["data"] == [], listed.get_data(as_text=True)[:300]
			)
			for how in (
				self.ask(self.resource(doctype, self.record.get(key, "anything"))),
				self.ask(self.method(method)),
				self.ask(self.method("frappe.desk.form.load.getdoctype"), doctype=doctype)
				if ms.states()[key] == ms.NEVER
				else self.ask(
					self.method("frappe.client.get"), doctype=doctype, name=self.record.get(key, "anything")
				),
			):
				self.assertGreaterEqual(how.status_code, 400, how.get_data(as_text=True)[:300])
			for name in self.reports.get(key, ()):
				ran = self.ask(self.method("frappe.desk.query_report.run"), report_name=name)
				self.assertGreaterEqual(ran.status_code, 400, name)
			found = self.ask(self.method("frappe.desk.search.search_link"), doctype=doctype, txt="")
			self.assertTrue(
				found.status_code >= 400 or not found.json["message"], found.get_data(as_text=True)[:300]
			)
			if address:
				self.assertTrue(mm.SwitchedOffPage(address).can_render())

	def test_each_app_never_added_and_switched_off(self):
		self.record, self.reports = {}, {}
		frappe.conf["sarathi_hosted"] = (
			1  # not patch.dict: at its end the list of removed modules would be the old one
		)
		self.addCleanup(frappe.conf.pop, "sarathi_hosted", None)
		for key in ms.MODULES:
			if ms.states()[key] == ms.NEVER:
				self.shut(key)
		on = [k for k, s in ms.states().items() if s == ms.ON and not ms.plan_made_of(k)]
		for key in sorted(on, key=lambda k: k == "telephony"):  # Customer Support before Calling
			doctype = WAYS[key][0]
			self.assertLess(
				self.ask(self.method(WAYS[key][1])).status_code,
				400,
				f"{key}: the method must work while it is on",
			)
			self.record[key] = self.a_record_of(doctype)
			self.reports[key] = [self.a_report_on(doctype)]
			if key != "raven":  # there, only the members of a channel read its messages
				seen = self.ask(self.resource(doctype)).get_data(as_text=True)
				self.assertIn(self.record[key], seen, "it must be there to be seen while the app is on")
			ran = self.ask(self.method("frappe.desk.query_report.run"), report_name=self.reports[key][0])
			self.assertEqual(ran.status_code, 200, ran.get_data(as_text=True)[:300])
			ms.take_off(key)
			self.addCleanup(self.put_back, key)
			self.shut(key)

	def put_back(self, key):
		if ms.states()[key] == ms.REMOVED:
			ms.put_back(key)
		self.assertEqual(ms.states()[key], ms.ON)

	def a_record_of(self, doctype) -> str:
		doc = frappe.new_doc(doctype)
		doc.name = "987654321"  # some of them are counted, and take only numbers
		doc.db_insert()
		self.addCleanup(self.drop, doctype, doc.name)
		frappe.db.commit()
		return doc.name

	def a_report_on(self, doctype) -> str:
		name = f"P907 {doctype}"
		self.drop("Report", name)
		frappe.get_doc(
			{
				"doctype": "Report",
				"report_name": name,
				"ref_doctype": doctype,
				"report_type": "Query Report",
				"is_standard": "No",
				"query": f"select name from `tab{doctype}`",
				"roles": [{"role": "System Manager"}],
			}
		).insert(ignore_permissions=True)
		self.addCleanup(self.drop, "Report", name)
		frappe.db.commit()
		return name

	def drop(self, doctype, name):
		frappe.db.delete(doctype, {"name": name})
		if doctype == "Report":
			frappe.db.delete("Has Role", {"parent": name, "parenttype": "Report"})
		frappe.db.commit()
