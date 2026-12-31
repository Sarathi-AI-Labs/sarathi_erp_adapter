# SPDX-License-Identifier: GPL-3.0-only
"""Updates (story P8-07): what the account owner is told, what they may choose, and when an update starts at the latest."""

import datetime as dt
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import updates as up
from sarathi_erp_adapter.tests.test_my_modules import OTHER, OWNER, user

NOW = dt.datetime(2027, 1, 10, 15, 0)
D = dt.date


class TestUpdateDays(IntegrationTestCase):
	def test_a_feature_waits_six_months_and_a_fix_seven_days(self):
		self.assertEqual(up.last_start(D(2027, 1, 10), False, 1, []), dt.datetime(2027, 7, 10, 1))
		self.assertEqual(up.last_start(D(2027, 1, 10), True, 1, []), dt.datetime(2027, 1, 17, 1))

	def test_a_blocked_last_day_moves_it_on_but_not_for_ever(self):
		self.assertEqual(
			up.last_start(D(2027, 1, 10), True, 1, [(D(2027, 1, 17), D(2027, 1, 20))]),
			dt.datetime(2027, 1, 21, 1),
		)
		self.assertEqual(
			up.last_start(D(2027, 1, 10), True, 1, [(D(2027, 1, 1), D(2027, 12, 31))]),
			dt.datetime(2027, 1, 24, 1),
		)

	def test_reminders(self):
		fix = [
			n
			for n in range(0, 8)
			if up.remind_today(D(2027, 1, 10), D(2027, 1, 17), True, D(2027, 1, 10 + n))
		]
		self.assertEqual(fix, [1, 4, 6])
		day, seen = D(2027, 1, 11), []
		while day < D(2027, 7, 10):
			if up.remind_today(D(2027, 1, 10), D(2027, 7, 10), False, day):
				seen.append(day)
			day += dt.timedelta(days=1)
		self.assertEqual(seen[:4], [D(2027, m, 10) for m in (2, 3, 4, 5)])
		self.assertEqual(seen[-4:], [D(2027, 6, 12), D(2027, 6, 19), D(2027, 6, 26), D(2027, 7, 3)])


class TestUpdates(IntegrationTestCase):
	def setUp(self):
		user(OWNER, up.ROLE)
		user(OTHER, "System Manager")
		for doctype in (up.DOCTYPE, up.BLOCKED):
			frappe.db.delete(doctype)
		self.now = NOW
		for name, value in {
			"now_datetime": lambda: self.now,
			"_mail": lambda *a: self.mails.append(a),
		}.items():
			p = patch.object(up, name, side_effect=value)
			p.start()
			self.addCleanup(p.stop)
		self.mails = []
		self.addCleanup(frappe.set_user, "Administrator")

	def offer(self, version="v2027.01.0", urgent=False):
		up.offered(version, ["Payslips by WhatsApp"], urgent, 20, "v2026.12.0")
		return frappe.get_doc(up.DOCTYPE, version)

	def owner(self, function, *args):
		frappe.set_user(OWNER)
		try:
			return function(*args)
		finally:
			frappe.set_user("Administrator")

	def block(self, first, last):
		self.owner(up.block_days, str(first), str(last), "GST")

	def test_the_owner_is_told_once_and_nothing_starts_by_itself(self):
		self.offer()
		self.offer()
		self.assertEqual(len(self.mails), 1)
		self.assertTrue(
			frappe.db.exists("Notification Log", {"for_user": OWNER, "document_name": "v2027.01.0"})
		)
		self.assertIsNone(up.due())
		seen = self.owner(up.overview)
		self.assertEqual(
			(seen["offer"]["version"], seen["offer"]["notes"], seen["installed"]),
			("v2027.01.0", ["Payslips by WhatsApp"], "v2026.12.0"),
		)

	def test_only_the_account_owner_may_look_or_choose(self):
		self.offer()
		frappe.set_user(OTHER)
		for call in (
			up.overview,
			lambda: up.choose("v2027.01.0"),
			lambda: up.later("v2027.01.0"),
			lambda: up.block_days("2027-01-20", "2027-01-20"),
			lambda: up.set_quiet_hour(2),
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_now_and_at_a_time(self):
		self.offer()
		self.owner(up.choose, "v2027.01.0")
		self.assertEqual(up.due(), {"name": "v2027.01.0", "status": "Scheduled"})
		self.owner(up.choose, "v2027.01.0", "2027-01-12 22:00:00")
		self.assertIsNone(up.due())
		self.now = dt.datetime(2027, 1, 12, 22, 0, 30)
		self.assertEqual(up.due()["name"], "v2027.01.0")

	def test_the_admin_site_tells_every_client_before_an_update(self):
		self.offer()
		with (
			patch.dict(frappe.conf, {"sarathi_admin_site": 1}),
			patch.object(up.my_modules, "warn_people") as told,
		):
			self.owner(up.choose, "v2027.01.0", "2027-01-12 22:00:00")
			self.now = dt.datetime(2027, 1, 12, 21, 54)
			self.assertIsNone(up.due())
			self.now = dt.datetime(2027, 1, 12, 21, 56)
			self.assertEqual(up.due(), {"name": "v2027.01.0", "status": "Soon", "minutes": 4})
			self.assertIsNone(up.due())  # once
			self.now = dt.datetime(2027, 1, 12, 22, 0)
			self.assertEqual(up.due()["status"], "Scheduled")
			told.assert_called_once_with(dt.datetime(2027, 1, 12, 22, 0))

	def test_now_on_the_admin_site_leaves_the_clients_five_minutes(self):
		self.offer()
		with patch.dict(frappe.conf, {"sarathi_admin_site": 1}), patch.object(up.my_modules, "warn_people"):
			self.owner(up.choose, "v2027.01.0")
			self.assertEqual(up.due(), {"name": "v2027.01.0", "status": "Soon", "minutes": 5})
			self.assertIsNone(up.due())
			self.now += dt.timedelta(minutes=5)
			self.assertEqual(up.due()["status"], "Scheduled")

	def test_a_client_is_told_in_its_own_time(self):
		with patch.object(up.my_modules, "warn_people") as told:
			up.starts_soon(4)
		told.assert_called_once_with(NOW + dt.timedelta(minutes=4))

	def test_later_takes_the_time_back_and_the_last_day_still_holds(self):
		self.offer()
		self.owner(up.choose, "v2027.01.0", "2027-01-12 22:00:00")
		self.owner(up.later, "v2027.01.0")
		self.now = dt.datetime(2027, 1, 12, 22, 1)
		self.assertIsNone(up.due())
		self.now = dt.datetime(2027, 7, 10, 1, 1)
		self.assertEqual(up.due()["name"], "v2027.01.0")

	def test_a_fix_can_be_moved_inside_its_seven_days_only(self):
		self.assertEqual(self.offer(urgent=True).run_at, dt.datetime(2027, 1, 17, 1))
		self.owner(up.choose, "v2027.01.0", "2027-01-16 23:00:00")
		with self.assertRaises(frappe.ValidationError):
			self.owner(up.choose, "v2027.01.0", "2027-01-18 01:00:00")

	def test_nothing_starts_on_a_blocked_day(self):
		self.offer()
		self.block(D(2027, 1, 10), D(2027, 1, 11))
		for when in (None, "2027-01-11 23:00:00"):
			with self.assertRaises(frappe.ValidationError):
				self.owner(up.choose, "v2027.01.0", when)
		self.owner(up.choose, "v2027.01.0", "2027-01-12 23:00:00")
		self.block(D(2027, 1, 12), D(2027, 1, 13))  # blocked after the time was chosen
		self.assertEqual(frappe.db.get_value(up.DOCTYPE, "v2027.01.0", "run_at"), dt.datetime(2027, 1, 14, 1))

	def test_a_server_that_was_off_does_not_start_in_working_hours(self):
		self.offer()
		self.owner(up.choose, "v2027.01.0", "2027-01-12 01:00:00")
		self.now = dt.datetime(2027, 1, 12, 11, 0)
		self.assertIsNone(up.due())
		self.assertEqual(frappe.db.get_value(up.DOCTYPE, "v2027.01.0", "run_at"), dt.datetime(2027, 1, 13, 1))

	def test_a_newer_version_replaces_the_offer_and_keeps_the_earlier_last_day(self):
		self.offer(urgent=True)
		self.now = dt.datetime(2027, 1, 13, 9, 0)
		self.assertEqual(self.offer("v2027.01.1").last_day, D(2027, 1, 17))
		self.assertEqual(frappe.db.get_value(up.DOCTYPE, "v2027.01.0", "status"), "Replaced")
		with self.assertRaises(frappe.ValidationError):
			self.owner(up.choose, "v2027.01.0")

	def test_a_failed_version_is_not_tried_again_by_itself(self):
		self.offer()
		self.owner(up.choose, "v2027.01.0")
		up.started("v2027.01.0")
		self.assertEqual(up.due()["status"], "Running")
		up.finished("v2027.01.0", ok=False, message="disk full")
		self.offer()
		self.now = dt.datetime(2028, 1, 1)
		self.assertIsNone(up.due())
		self.assertIn("as it was before", self.mails[-1][1] + self.mails[-1][2])
		self.assertNotIn("disk full", self.mails[-1][2])  # for the person at Sarathi, not for the customer

	def test_the_last_seven_days_of_a_feature_bring_a_final_notice(self):
		self.offer()
		self.now = dt.datetime(2027, 7, 3, 9, 0)
		up.due()
		up.due()
		self.assertEqual(len(self.mails), 2)  # the offer, and one reminder that day
		self.assertIn("10-07-2027", self.mails[-1][2])

	def test_the_customer_chooses_the_quiet_hour(self):
		self.offer()
		self.addCleanup(frappe.db.set_default, up.HOUR, 1)
		self.owner(up.set_quiet_hour, 23)
		self.assertEqual(
			frappe.db.get_value(up.DOCTYPE, "v2027.01.0", "run_at"), dt.datetime(2027, 7, 10, 23)
		)
		with self.assertRaises(frappe.ValidationError):
			self.owner(up.set_quiet_hour, 24)

	def test_a_withdrawn_version_is_no_longer_offered(self):
		self.offer()
		self.owner(up.choose, "v2027.01.0")
		up.nothing_offered("v2026.12.0")
		self.assertIsNone(up.due())
		self.assertIsNone(self.owner(up.overview)["offer"])

	def test_a_withdrawn_version_that_is_approved_again_is_offered_again(self):
		self.offer()
		last_day = self.owner(up.overview)["offer"]["last_day"]
		up.nothing_offered("v2026.12.0")
		self.offer()
		offer = self.owner(up.overview)["offer"]
		self.assertEqual(
			(offer["version"], offer["status"], offer["last_day"]), ("v2027.01.0", "Offered", last_day)
		)
