# SPDX-License-Identifier: GPL-3.0-only
"""A suspended client (story P9-08): nobody gets in except Sarathi, nothing runs by itself, and resuming brings back what was there."""

from unittest.mock import patch

import frappe
import frappe.tests.test_api as api
from frappe.tests.test_api import FrappeAPITestCase
from frappe.utils.password import update_password
from frappe.utils.scheduler import is_scheduler_inactive

from sarathi_erp_adapter import delivery, suspension
from sarathi_erp_adapter.tests.test_my_modules import user

PERSON, WORD = "p908.person@example.com", frappe.generate_hash(length=20)


class TestSuspension(FrappeAPITestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		user(PERSON, "System Manager")
		update_password(PERSON, WORD)
		person = frappe.get_doc("User", PERSON)
		person.api_key, cls.secret = frappe.generate_hash(length=15), frappe.generate_hash(length=15)
		person.api_secret = cls.secret
		person.save(ignore_permissions=True)
		cls.key = person.api_key
		frappe.db.commit()  # the requests come on a connection of their own

	def setUp(self):
		self.addCleanup(suspension.resume)
		self.TEST_CLIENT = api.get_test_client()  # nobody is signed in there

	def sid_of(self, name) -> str:
		from frappe.auth import CookieManager, LoginManager
		from frappe.utils import set_request

		with patch.object(frappe.local, "request", None, create=True):
			set_request(path="/")
			frappe.local.cookie_manager = CookieManager()
			frappe.local.login_manager = LoginManager()
			frappe.local.login_manager.login_as(name)
			sid = frappe.session.sid
		frappe.set_user("Administrator")
		frappe.db.commit()
		return sid

	def with_key(self, path):
		with patch.object(api, "authorization_token", f"{self.key}:{self.secret}"):
			return self.get(path, headers={"Authorization": f"token {self.key}:{self.secret}"})

	def login(self, name, word):
		return self.post("/api/method/login", {"usr": name, "pwd": word})

	def assertNotice(self, response):
		self.assertEqual(response.status_code, 403, response.get_data(as_text=True)[:200])
		self.assertIn("account is paused", response.get_data(as_text=True))

	def test_everybody_gets_the_notice_at_once(self):
		sid = self.sid_of(PERSON)
		who = self.method("frappe.auth.get_logged_user")
		self.assertEqual(self.get(who, {"sid": sid}).json["message"], PERSON)
		self.assertEqual(self.with_key(who).json["message"], PERSON)
		self.assertEqual(self.login(PERSON, WORD).status_code, 200)
		suspension.suspend()
		self.assertNotice(self.get(who, {"sid": sid}))
		self.assertNotice(self.get(self.resource("ToDo"), {"sid": sid}))
		self.assertNotice(self.with_key(who))
		self.assertNotice(self.login(PERSON, WORD))
		for page in ("/desk", "/", "/login", "/orders", "/private/files/x.pdf", "/api/method/upload_file"):
			self.assertNotice(self.get(page))
		suspension.resume()
		self.assertEqual(self.get(who, {"sid": sid}).json["message"], PERSON)
		self.assertEqual(self.with_key(who).json["message"], PERSON)

	def test_a_page_is_a_page_and_a_call_gets_json(self):
		suspension.suspend()
		page, call = self.get("/desk"), self.get(self.method("frappe.auth.get_logged_user"))
		self.assertIn("text/html", page.content_type)
		self.assertEqual(call.json["exc_type"], "AccountPaused")
		self.assertIn(
			"account is paused", call.json["_server_messages"]
		)  # what the desk shows in an open tab
		self.assertIn("no-store", page.headers["Cache-Control"])

	def test_sarathi_still_gets_in(self):
		suspension.suspend()
		self.assertEqual(self.get("/api/method/ping").json["message"], "pong")
		page = self.get(suspension.OUR_LOGIN)
		self.assertEqual(page.status_code, 200)
		self.assertIn("login", page.get_data(as_text=True).lower())
		self.assertNotice(self.get("/api/method/ping/../frappe.auth.get_logged_user"))
		sid = self.sid_of("Administrator")
		self.assertEqual(self.get(self.resource("ToDo"), {"sid": sid}).status_code, 200)

	def test_the_address_of_our_login_opens_nothing_else(self):
		suspension.suspend()
		self.assertNotice(self.get("/desk?" + suspension.OUR_LOGIN.partition("?")[2]))
		self.assertNotice(self.post(suspension.OUR_LOGIN, {"cmd": "login", "usr": PERSON, "pwd": WORD}))

	def test_nothing_runs_by_itself_and_core_gets_no_work(self):
		self.assertFalse(frappe.conf.get("disable_scheduler"))
		before = frappe.get_all("Scheduled Job Type", ["name", "stopped"], order_by="name")
		suspension.suspend()
		self.assertTrue(is_scheduler_inactive(verbose=False))
		with patch.object(delivery.requests, "post") as post:
			event = frappe.get_doc(
				{"doctype": "Sarathi Outbox Event", "event_id": "p908", "status": "Pending"}
			)
			event.db_insert()
			self.addCleanup(frappe.db.delete, "Sarathi Outbox Event", {"event_id": "p908"})
			self.assertEqual(delivery.send("p908"), "Pending")
		post.assert_not_called()
		suspension.resume()
		self.assertFalse(frappe.conf.get("disable_scheduler"))
		self.assertEqual(before, frappe.get_all("Scheduled Job Type", ["name", "stopped"], order_by="name"))

	def test_a_scheduler_that_was_off_before_stays_off(self):
		from frappe.installer import update_site_config

		update_site_config("disable_scheduler", 1)
		self.addCleanup(suspension._put, "disable_scheduler", None)
		suspension.suspend()
		suspension.suspend()  # again, as after a command that was cut off
		suspension.resume()
		self.assertTrue(is_scheduler_inactive(verbose=False))

	def test_twice_is_once(self):
		self.assertFalse(suspension.resume()["changed"])
		self.assertTrue(suspension.suspend()["changed"])
		self.assertFalse(suspension.suspend()["changed"])
		self.assertTrue(suspension.active())
		self.assertTrue(suspension.resume()["changed"])
		self.assertFalse(suspension.active())

	def test_opening_the_site_after_an_update_or_a_restore_does_not_resume_it(self):
		from frappe.installer import update_site_config

		suspension.suspend()
		update_site_config("maintenance_mode", 1)
		update_site_config("maintenance_mode", 0)
		frappe.clear_cache()
		self.assertTrue(suspension.active())
		self.assertNotice(self.get("/desk"))

	def test_nobody_suspends_or_resumes_over_the_web(self):
		self.assertFalse([f for f in frappe.whitelisted if f.__module__ == suspension.__name__])
