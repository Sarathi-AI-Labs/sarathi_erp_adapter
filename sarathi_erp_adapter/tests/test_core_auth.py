# SPDX-License-Identifier: GPL-3.0-only
"""Story P4-14 on a bench: encrypted keys, tokens per user, fetch-as-user, replay.
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_core_auth"""

import base64
import json
from unittest import mock

import frappe
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import core_auth, core_tokens
from sarathi_erp_adapter.tests.on_plan import needs_books


def pair():
	k = Ed25519PrivateKey.generate()
	return (
		base64.b64encode(k.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())).decode(),
		base64.b64encode(k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode(),
	)


def make_user(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0}
		).insert(ignore_permissions=True)
	user = frappe.get_doc("User", email)
	user.roles = []
	for r in roles:
		user.append("roles", {"role": r})
	user.save(ignore_permissions=True)
	return email


def _drop_orphans_of_deleted_test_companies():
	"""Deleting a company leaves its accounts, cost centres and warehouses behind; the next company with the same abbreviation then cannot
	create its chart of accounts (no default receivable account, "Party Account None currency"). Remove what belongs to a test company
	that no longer exists."""
	for dt in ("Account", "Cost Center", "Warehouse"):
		for co in frappe.get_all(
			dt, {"company": ["like", "P4%"]}, pluck="company", distinct=True
		) + frappe.get_all(dt, {"company": "P508 Co"}, pluck="company", distinct=True):
			if not frappe.db.exists("Company", co):
				frappe.db.delete(dt, {"company": co})


def purge_fixtures(since):
	"""Delete what the P4 tests created and committed on the shared dev site (a company's creation commits, so a rollback cannot take
	it back; left behind, it breaks other tests that pick 'the' company or address). Called as a class cleanup."""
	frappe.set_user("Administrator")
	companies = frappe.get_all("Company", {"company_name": ["like", "P4%"]}, pluck="name")
	companies += frappe.get_all("Company", {"company_name": "P508 Co"}, pluck="name")
	boms = frappe.get_all("BOM", {"company": ["in", companies or [""]]}, pluck="name") + frappe.get_all(
		"BOM", {"item": ["like", "P414-%"]}, pluck="name"
	)
	for bom in dict.fromkeys(boms):  # a BOM blocks deleting its company, so these go first
		frappe.db.set_value("BOM", bom, "docstatus", 2)
		frappe.delete_doc("BOM", bom, force=1, ignore_permissions=True, delete_permanently=True)
	for co in companies:
		for n in frappe.get_all("Sales Invoice", {"company": co}, pluck="name"):
			frappe.db.set_value(
				"Sales Invoice", n, "docstatus", 0
			)  # a test sets 1 without posting; deleting needs a draft
			frappe.delete_doc("Sales Invoice", n, force=1, ignore_permissions=True, delete_permanently=True)
		for a in frappe.get_all(
			"Dynamic Link",
			{"link_doctype": "Company", "link_name": co, "parenttype": "Address"},
			pluck="parent",
		):
			frappe.delete_doc("Address", a, force=1, ignore_permissions=True, delete_permanently=True)
		frappe.delete_doc("Company", co, force=1, ignore_permissions=True, delete_permanently=True)
	_drop_orphans_of_deleted_test_companies()
	for wo in frappe.get_all("Work Order", {"production_item": "P414-ITEM"}, pluck="name"):
		frappe.db.delete("ToDo", {"reference_type": "Work Order", "reference_name": wo})
		frappe.delete_doc("Work Order", wo, force=1, ignore_permissions=True, delete_permanently=True)
	for dt in (
		"Sarathi Outbox Event",
		"Sarathi Aggregate Version",
		"Sarathi Token Seen",
		"Sarathi Command Log",
	):
		if frappe.db.table_exists(dt):
			frappe.db.delete(dt, {"creation": [">=", since]})
	frappe.db.delete("User Permission", {"user": ["like", "p508.%"]})
	users = frappe.get_all("User", {"name": ["like", "p4%@example.com"]}, pluck="name")
	users += frappe.get_all("User", {"name": ["like", "p508.%@example.com"]}, pluck="name")
	for u in users:
		frappe.delete_doc("User", u, force=1, ignore_permissions=True, delete_permanently=True)
	for dt, n in (
		("Item", "P414-ITEM"),
		("Item", "P414-RAW"),
		("Item", "P414-NOBOM"),
		("Customer", "P414 Customer"),
	):
		if frappe.db.exists(dt, n):
			frappe.delete_doc(dt, n, force=1, ignore_permissions=True, delete_permanently=True)
	frappe.db.commit()


class TestCoreAuth(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(purge_fixtures, frappe.utils.now_datetime())

	def setUp(self):
		self.adapter_priv, self.adapter_pub = pair()
		self.core_priv, self.core_pub = pair()
		core_auth.set_keys("adapter-t-1", self.adapter_priv, "core-t-1", self.core_pub, "http://core:8080")
		self.addCleanup(frappe.set_user, "Administrator")
		# verifying a token commits its id (so a replay is caught even if the request later fails); a test must not commit its fixtures
		commit = mock.patch.object(frappe.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)

	def core_token(self, user, **kw):
		from sarathi_erp_adapter.tests.test_core_tokens_support import forge

		return forge(self.core_priv, user, frappe.local.site, **kw)

	def test_the_private_key_is_encrypted_at_rest_and_never_in_the_document_value(self):
		raw = frappe.db.sql(
			"select value from `tabSingles` where doctype=%s and field=%s",
			("Sarathi Core Settings", "adapter_private_key"),
		)
		self.assertNotIn(self.adapter_priv, str(raw))
		self.assertEqual(core_auth._settings().get_password("adapter_private_key"), self.adapter_priv)

	def test_issue_token_is_for_the_session_user_with_capabilities_from_their_roles(self):
		stock = make_user("p414.stock@example.com", ["Stock User"])
		boss = make_user("p414.boss@example.com", ["System Manager"])
		out = {}
		for u in (stock, boss):
			frappe.set_user(u)
			out[u] = core_auth.issue_token()
		self.assertEqual(
			out[stock]["capabilities"], ["agents:read", "forecasting:read", "planning:read"]
		)  # agents:read: every Desk User may ask the assistant
		self.assertIn("settings:read", out[boss]["capabilities"])
		claims = json.loads(core_tokens._unb64(out[stock]["token"].split(".")[1]))
		self.assertEqual((claims["user"], claims["tenant"]), (stock, frappe.local.site))

	def test_a_guest_gets_no_token(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			core_auth.issue_token()

	def test_fetching_records_needs_the_records_capability_not_just_any_core_token(self):
		user = make_user("p414.cap@example.com", ["Stock User"])
		with self.assertRaises(
			frappe.PermissionError
		):  # a token Core made for forecasting does not open a person's records
			core_auth.verified_user(self.core_token(user, caps=("forecasting:read",)), "records:read")
		self.assertEqual(
			core_auth.verified_user(self.core_token(user, caps=("records:read",)), "records:read"), user
		)

	def test_what_core_fetches_has_salary_bank_and_identity_values_removed_and_the_session_is_put_back(self):
		from unittest import mock

		rows = [
			{
				"name": "X-1",
				"customer_name": "Asha Traders",
				"remarks": "pay a/c no 123456789012 ",
				"pan": "ABCDE1234F",
				"grand_total": 10.5,
				"modified": frappe.utils.now_datetime(),
			}
		]
		before = frappe.session.user
		with (
			mock.patch.object(core_auth, "bearer", return_value="t"),
			mock.patch.object(core_auth, "verified_user", return_value="Administrator"),
			mock.patch.object(core_auth, "list_records", return_value=rows),
		):
			out = core_auth.fetch_records("Sales Invoice")
		text = json.dumps(out)
		self.assertNotIn("ABCDE1234F", text)
		self.assertNotIn("123456789012", text)
		self.assertEqual((out[0]["customer_name"], out[0]["grand_total"]), ("Asha Traders", 10.5))
		self.assertEqual(frappe.session.user, before)

	def test_a_system_token_may_carry_ai_read_for_monitoring_but_not_an_arbitrary_capability(self):
		claims = json.loads(core_tokens._unb64(core_auth.system_token(("ai:read",)).split(".")[1]))
		self.assertEqual((claims["user"], claims["capabilities"]), ("sarathi-adapter", ["ai:read"]))
		with self.assertRaises(ValueError):
			core_auth.system_token(("settings:read",))

	def test_a_replayed_core_token_is_refused(self):
		user = make_user("p414.replay@example.com", ["Stock User"])
		token = self.core_token(user)
		self.assertEqual(core_auth.verified_user(token), user)
		with self.assertRaises(frappe.PermissionError):
			core_auth.verified_user(token)

	def test_a_token_for_a_disabled_or_unknown_user_is_refused(self):
		with self.assertRaises(frappe.PermissionError):
			core_auth.verified_user(self.core_token("nobody@example.com"))

	def test_only_allowlisted_doctypes_and_known_fields_and_small_pages(self):
		frappe.set_user("Administrator")
		with self.assertRaises(frappe.PermissionError):
			core_auth.list_records("User")
		with self.assertRaises(frappe.ValidationError):
			core_auth.list_records("Item", fields=["name", "no_such_field"])
		with self.assertRaises(frappe.ValidationError):
			core_auth.list_records("Item", limit=101)
		with self.assertRaises(frappe.ValidationError):
			core_auth.list_records("Item", filters={"bogus": 1})

	@needs_books
	def test_fetch_as_user_hides_another_companys_invoices(self):
		# two companies, one invoice each (inserted as drafts: permissions, not accounting, are under test)
		frappe.set_user("Administrator")
		a, b = _company("P414 Co A", "PA"), _company("P414 Co B", "PB")
		inv_a, inv_b = _invoice(a), _invoice(b)
		user = make_user("p414.accounts@example.com", ["Accounts User"])
		frappe.get_doc(
			{"doctype": "User Permission", "user": user, "allow": "Company", "for_value": a}
		).insert(ignore_permissions=True)
		frappe.clear_cache(user=user)
		frappe.set_user(user)
		names = {
			r["name"] for r in core_auth.list_records("Sales Invoice", fields=["name", "company"], limit=100)
		}
		self.assertIn(inv_a, names)
		self.assertNotIn(inv_b, names)

	def test_core_sends_its_token_in_its_own_header_because_frappe_refuses_a_foreign_bearer_token(self):
		"""Frappe v16 answers 401 to an `Authorization: Bearer x` it cannot match to OAuth or an API key, before any method runs."""
		from unittest import mock

		def headers(values):
			return mock.patch.object(
				frappe, "get_request_header", side_effect=lambda key, default=None: values.get(key, default)
			)

		with headers({"X-Sarathi-Core-Token": " a.b.c "}):
			self.assertEqual(core_auth.bearer(), "a.b.c")
		with headers({"Authorization": "Bearer d.e.f"}):
			self.assertEqual(core_auth.bearer(), "d.e.f")  # in-process callers and old tests
		with headers({"X-Sarathi-Core-Token": "own.token.x", "Authorization": "Bearer other.y.z"}):
			self.assertEqual(core_auth.bearer(), "own.token.x")  # the Sarathi header wins
		with headers({}):
			self.assertEqual(core_auth.bearer(), "")


def _company(name, abbr):
	if frappe.db.exists("Company", name):
		return name
	return (
		frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": name,
				"abbr": abbr,
				"default_currency": "INR",
				"country": "India",
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def _invoice(company):
	cust = "P414 Customer"
	if not frappe.db.exists("Customer", cust):
		frappe.get_doc({"doctype": "Customer", "customer_name": cust, "customer_type": "Company"}).insert(
			ignore_permissions=True
		)
	inv = frappe.get_doc(
		{
			"doctype": "Sales Invoice",
			"company": company,
			"customer": cust,
			"posting_date": "2026-12-19",
			"due_date": "2026-12-31",
			"currency": "INR",
			"set_posting_time": 1,
			"items": [{"item_code": _item(), "qty": 1, "rate": 100}],
		}
	)
	inv.flags.ignore_mandatory = True
	inv.insert(ignore_permissions=True)
	return inv.name


def _item():
	code = "P414-ITEM"
	if not frappe.db.exists("Item", code):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_group": "All Item Groups",
				"stock_uom": "Nos",
				"is_stock_item": 0,
				"gst_hsn_code": "85044090",
			}
		).insert(ignore_permissions=True)
	return code


class TestConnectFromEnv(IntegrationTestCase):
	def test_the_connection_is_installed_from_the_environment_and_a_moved_site_keeps_its_adapter_key(self):
		priv, pub = pair()
		_, core_pub = pair()
		self.addCleanup(core_auth.set_keys, "adapter-t-1", priv, "core-t-1", pub, "http://core.invalid")
		core_auth.set_keys("adapter-t-1", priv, "core-t-1", pub, "http://core.invalid")
		_, new_core_pub = pair()
		with mock.patch.dict(
			"os.environ",
			{"SARATHI_CORE_KEY_ID": "core-t-2", "SARATHI_CORE_PUBLIC_KEY": new_core_pub},
			clear=False,
		):
			core_auth.connect_from_env()
		doc = frappe.get_single(core_auth.SETTINGS)
		self.assertEqual(
			(doc.core_key_id, doc.core_public_key, doc.adapter_key_id),
			("core-t-2", new_core_pub, "adapter-t-1"),
		)
		self.assertEqual(doc.core_url, "http://core.invalid")
		new_priv, _ = pair()
		env = {
			"SARATHI_CORE_KEY_ID": "core-t-3",
			"SARATHI_CORE_PUBLIC_KEY": core_pub,
			"SARATHI_CORE_URL": "http://core:8080",
			"SARATHI_ADAPTER_KEY_ID": "adapter-t-9",
			"SARATHI_ADAPTER_PRIVATE_KEY": new_priv,
		}
		with mock.patch.dict("os.environ", env, clear=False):
			core_auth.connect_from_env()
		doc = frappe.get_single(core_auth.SETTINGS)
		self.assertEqual(
			(doc.core_url, doc.adapter_key_id, doc.core_key_id),
			("http://core:8080", "adapter-t-9", "core-t-3"),
		)

	def test_a_missing_core_key_is_refused(self):
		with mock.patch.dict("os.environ", {}, clear=True):
			with self.assertRaises(frappe.ValidationError):
				core_auth.connect_from_env()
