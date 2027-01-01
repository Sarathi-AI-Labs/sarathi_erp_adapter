# SPDX-License-Identifier: GPL-3.0-only
"""P9-28: on a hosted site, the account Administrator is Sarathi's alone. Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_hosted_admin"""

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.automation_engine import runner
from frappe.tests import IntegrationTestCase
from frappe.utils import set_request
from frappe.utils.password import check_password, update_password

from sarathi_erp_adapter import hosted_admin

CLIENT = "hosted-admin@example.com"
SOURCE = "Hosted Admin Key"
METHOD = "frappe.utils.scheduler.is_scheduler_disabled"


def key_record():
	if not frappe.db.exists("DocType", SOURCE):
		fields = [("user", "Data"), ("api_key", "Data"), ("api_secret", "Password"), ("enabled", "Check")]
		frappe.get_doc(
			{
				"doctype": "DocType",
				"name": SOURCE,
				"module": "Core",
				"custom": 1,
				"fields": [{"fieldname": f, "label": f, "fieldtype": t} for f, t in fields],
				"permissions": [{"role": "System Manager", "read": 1, "write": 1, "create": 1}],
			}
		).insert()
	return lambda user, key: frappe.get_doc(
		{"doctype": SOURCE, "user": user, "api_key": key, "api_secret": "secret", "enabled": 1}
	).insert()


class HostedCase(IntegrationTestCase):
	def setUp(self):
		before = {k: frappe.local.conf.get(k) for k in ("sarathi_hosted",)}
		request = getattr(frappe.local, "request", None)

		def restore():
			frappe.set_user("Administrator")
			frappe.local.conf.update(before)
			frappe.local.request = request
			frappe.local.job = None

		self.addCleanup(restore)
		if not frappe.db.exists("User", CLIENT):
			frappe.get_doc(
				{"doctype": "User", "email": CLIENT, "first_name": "Client", "send_welcome_email": 0}
			).insert(ignore_permissions=True)
		frappe.get_doc("User", CLIENT).add_roles("System Manager")
		frappe.local.conf["sarathi_hosted"] = 1

	def as_client(self):
		set_request(method="POST", path="/api/method/ping")
		frappe.set_user(CLIENT)

	def in_a_job(self):
		frappe.local.job = frappe._dict(method="x")


class TestSigningIn(HostedCase):
	def sign_in(self, user):
		key = frappe.generate_hash(length=12)
		key_record()(user, key)
		set_request(
			path="/api/method/ping",
			headers={"Authorization": f"token {key}:secret", "Frappe-Authorization-Source": SOURCE},
		)
		frappe.set_user("Guest")
		login = SimpleNamespace(user="Guest")
		with patch.object(frappe.local, "login_manager", login, create=True):
			frappe.auth.validate_auth()
		return frappe.session.user

	def test_no_key_signs_in_as_administrator(self):
		with self.assertRaises(frappe.AuthenticationError):
			self.sign_in("Administrator")

	def test_other_keys_go_on_working(self):
		self.assertEqual(self.sign_in(CLIENT), CLIENT)

	def test_a_customers_own_server_is_left_alone(self):
		frappe.local.conf["sarathi_hosted"] = 0
		self.assertEqual(self.sign_in("Administrator"), "Administrator")


class TestTheRecord(HostedCase):
	def notify(self, field, value):
		"""What a notification rule with "set property after alert" does."""
		rule = frappe.get_doc(
			{
				"doctype": "Notification",
				"name": frappe.generate_hash(length=10),
				"subject": "x",
				"message": "x",
				"document_type": "User",
				"event": "Save",
				"channel": "System Notification",
				"set_property_after_alert": field,
				"property_value": value,
				"recipients": [{"receiver_by_document_field": "name"}],
			}
		)
		with patch.object(type(rule), "send_notification_by_channel"), patch.object(type(rule), "log_error"):
			rule.send(frappe.get_doc("User", "Administrator"))

	def test_a_notification_does_not_give_administrator_a_password(self):
		update_password("Administrator", "Before-it-4711")
		self.in_a_job()
		self.notify("new_password", "Known-to-client-4711")
		self.assertEqual(check_password("Administrator", "Before-it-4711"), "Administrator")

	def test_nor_a_key_to_reset_it(self):
		self.in_a_job()
		self.notify("reset_password_key", "abc")
		self.assertNotEqual(frappe.db.get_value("User", "Administrator", "reset_password_key"), "abc")

	def test_notifications_go_on_changing_other_people(self):
		doc = frappe.get_doc("User", CLIENT)
		doc.flags.in_notification_update = True
		doc.bio = "changed"
		doc.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("User", CLIENT, "bio"), "changed")

	def test_sarathi_may_change_it_in_the_browser_and_on_the_server(self):
		frappe.get_doc("User", "Administrator").save()
		set_request(method="POST", path="/api/method/ping")
		frappe.set_user("Administrator")
		frappe.get_doc("User", "Administrator").save()


class TestWhatRunsAlone(HostedCase):
	def rule(self, **values):
		return frappe.get_doc(
			{
				"doctype": "Automation Flow",
				"title": frappe.generate_hash(length=8),
				"trigger_type": "Manual",
				"document_type": "ToDo",
				**values,
			}
		).insert()

	def test_an_automation_acts_as_the_person_who_wrote_it(self):
		self.as_client()
		rule = self.rule()
		self.assertEqual(rule.automation_user, CLIENT)

	def test_also_when_something_of_administrators_sets_it_off(self):
		self.as_client()
		by_trigger, by_owner = self.rule(run_as="Triggering User"), self.rule(run_as="Document Owner")
		hosted_admin.guard()
		row, doc = frappe._dict(triggered_by="Administrator"), frappe._dict(owner="Administrator")
		self.assertEqual(runner._execution_user(by_trigger, row, doc), CLIENT)
		self.assertEqual(runner._execution_user(by_owner, row, doc), CLIENT)
		self.assertEqual(runner._execution_user(by_trigger, frappe._dict(triggered_by="Guest"), doc), "Guest")
		frappe.db.set_value("Automation Flow", by_trigger.name, "modified_by", "Administrator")
		by_trigger.reload()
		self.assertEqual(runner._execution_user(by_trigger, row, doc), CLIENT)

	def test_on_a_customers_own_server_it_stays_administrator(self):
		hosted_admin.guard()
		frappe.local.conf["sarathi_hosted"] = 0
		rule = frappe._dict(run_as="Automation User", owner=CLIENT, modified_by=CLIENT)
		self.assertEqual(runner._execution_user(rule, frappe._dict(), None), "Administrator")

	def test_an_ai_trigger_does_not_run_as_administrator(self):
		self.as_client()
		for account in ("Administrator", ""):
			trigger = frappe._dict(doctype="Flow Trigger", run_as=account, owner="Administrator", enabled=1)
			self.assertRaises(frappe.PermissionError, hosted_admin.check_trigger, trigger)
		hosted_admin.check_trigger(frappe._dict(run_as=CLIENT, owner=CLIENT, enabled=1))

	def test_nobody_at_the_client_chooses_what_the_scheduler_calls(self):
		self.as_client()
		job = {"doctype": "Scheduled Job Type", "method": METHOD, "frequency": "Daily"}
		self.assertRaises(frappe.PermissionError, frappe.get_doc(job).insert)
		old = frappe.get_doc("Scheduled Job Type", {"method": ("like", "frappe.%"), "frequency": "Daily"})
		old.stopped = 1
		old.save()
		old.method = METHOD
		self.assertRaises(frappe.PermissionError, old.save)

	def test_updates_go_on_writing_scheduled_jobs(self):
		frappe.get_doc({"doctype": "Scheduled Job Type", "method": METHOD, "frequency": "Weekly"}).insert()

	def test_a_package_is_not_imported(self):
		self.as_client()
		self.assertRaises(
			frappe.PermissionError, frappe.get_doc({"doctype": "Package Import", "activate": 0}).insert
		)
		frappe.local.conf["sarathi_hosted"] = 0
		frappe.get_doc({"doctype": "Package Import", "activate": 0}).insert()


class TestHooks(HostedCase):
	def test_they_are_in_place(self):
		for hook, name in (
			("auth_hooks", "refuse_sign_in"),
			("before_request", "guard"),
			("before_job", "guard"),
		):
			self.assertIn(f"sarathi_erp_adapter.hosted_admin.{name}", frappe.get_hooks(hook))
		self.assertIn(
			"sarathi_erp_adapter.hosted_admin.check_trigger",
			frappe.get_hooks("doc_events")["Flow Trigger"]["validate"],
		)
