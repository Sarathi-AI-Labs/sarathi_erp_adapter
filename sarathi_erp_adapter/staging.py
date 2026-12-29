# SPDX-License-Identifier: GPL-3.0-only
"""Cleaning a restored copy for staging, inside Frappe (story P2-10, architecture section 12.4 steps 3 and 4).

Run only through `bench --site <copy> sarathi-sanitize-staging`, which the operator's sanitize-staging script calls after
it has stopped the background processes and restored the copy. It refuses unless the site is marked as a staging copy
(`sarathi_staging`), its scheduler is paused, its emails muted and it is in maintenance mode, so it can never clean a
live tenant by mistake.

Step 3, credentials: every stored secret (all Password fields live in `__Auth`) except user login passwords is deleted;
every user but Administrator gets a new random password and no API key; email accounts stop sending and receiving;
webhooks, OAuth tokens and integration logs are deleted; secret-like plain fields are emptied.
Step 4, personal data: names, phones, emails, addresses, bank details, PAN (also inside GSTINs), Aadhaar and salaries
are replaced by deterministic masks (one value always gives the same mask within a run, so a customer's name on an
invoice still matches the customer); Customer, Supplier, Contact, Address and User records named after a person are
renamed with their links; logs and texts that copy personal data (versions, communications, comments, email queue,
deleted documents) are deleted.
The tenant key pairs (story P3) are not stored by this release.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import string

import frappe

REQUIRED_FLAGS = ("sarathi_staging", "pause_scheduler", "mute_emails", "maintenance_mode")
TEXT_TYPES = (
	"Data",
	"Small Text",
	"Text",
	"Long Text",
	"Read Only",
	"Phone",
	"Autocomplete",
	"Text Editor",
	"HTML Editor",
)
KEEP_USERS = ("Administrator", "Guest")

# Personal data, by field name, in any DocType (standard and custom fields alike).
FIELD_KINDS = {
	**dict.fromkeys(
		(
			"customer_name",
			"supplier_name",
			"party_name",
			"lead_name",
			"contact_display",
			"employee_name",
			"address_title",
			"bank_account_holder",
			"guardian_name",
			"prospect_name",
			"customer",
			"supplier",
			"link_title",
		),
		"party",
	),
	"username": "username",
	**dict.fromkeys(("first_name", "middle_name", "last_name", "full_name", "person_name"), "person"),
	**dict.fromkeys(
		(
			"email_id",
			"email",
			"personal_email",
			"company_email",
			"prefered_email",
			"contact_email",
			"user_id",
			"email_address",
		),
		"email",
	),
	**dict.fromkeys(
		(
			"phone",
			"mobile_no",
			"cell_number",
			"contact_mobile",
			"contact_phone",
			"phone_no",
			"fax",
			"emergency_phone_number",
			"whatsapp_no",
			"mobile",
		),
		"phone",
	),
	**dict.fromkeys(
		(
			"address_line1",
			"address_line2",
			"address_display",
			"shipping_address",
			"dispatch_address",
			"company_address_display",
			"current_address",
			"permanent_address",
			"billing_address",
			"customer_address_display",
			"supplier_address_display",
			"primary_address",
		),
		"address",
	),
	**dict.fromkeys(("pan", "pan_number"), "pan"),
	**dict.fromkeys(("bank_ac_no", "bank_account_no", "iban"), "bank"),
	**dict.fromkeys(("ifsc_code", "branch_code"), "ifsc"),
}
# Field names that hold personal data only in one DocType (elsewhere they are the tenant's own data).
DOCTYPE_FIELD_KINDS = {("Contact", "company_name"): "party"}
# "customer" and "supplier" are Link fields in most DocTypes and are renamed, not masked: only text fields are masked.
GSTIN_FIELD = re.compile(r"(^|_)gstin$")
AADHAAR_FIELD = re.compile(r"aadhaar")
SECRET_FIELD = re.compile(
	r"(^|_)(api_key|api_secret|secret|client_secret|access_token|refresh_token|token|password)$"
)
# Salaries: every Currency field of these DocTypes is scaled by one factor per employee.
SALARY_DOCTYPES = (
	"Salary Slip",
	"Salary Structure Assignment",
	"Additional Salary",
	"Employee Incentive",
	"Retention Bonus",
	"Job Offer",
	"Employee",
)
SALARY_CHILDREN = {"Salary Detail": "Salary Slip"}
# Logs and texts that copy personal data or secrets: deleted outright.
DELETED_TABLES = (
	"Version",
	"Deleted Document",
	"Email Queue",
	"Email Queue Recipient",
	"Communication",
	"Communication Link",
	"Comment",
	"Activity Log",
	"Access Log",
	"Error Log",
	"Route History",
	"Notification Log",
	"Integration Request",
	"Unhandled Email",
	"Webhook Request Log",
	"Webhook",
	"Webhook Header",
	"Webhook Data",
	"OAuth Bearer Token",
	"OAuth Authorization Code",
	"Token Cache",
	"Prepared Report",
	"Energy Point Log",
	"Sessions",
	# the adapter's own logs: event payloads, command requests, signed-token ids and reconciliation reports describe production
	"Sarathi Outbox Event",
	"Sarathi Command Log",
	"Sarathi Token Seen",
	"Sarathi Reconciliation Report",
)
RENAMED = (("Customer", "customer_name", "party"), ("Supplier", "supplier_name", "party"))

GSTIN_CHARS = string.digits + string.ascii_uppercase


class Refused(Exception):
	pass


def missing_flags(conf) -> list[str]:
	return [flag for flag in REQUIRED_FLAGS if not conf.get(flag)]


def gstin_check_char(first14: str) -> str:
	"""The 15th character of a GSTIN: the published mod-36 check over the first 14 characters."""
	total = 0
	for i, char in enumerate(first14.upper()):
		product = GSTIN_CHARS.index(char) * (1 if i % 2 == 0 else 2)
		total += product // 36 + product % 36
	return GSTIN_CHARS[(36 - total % 36) % 36]


class Masker:
	"""Deterministic masks: the same value always gives the same mask within one run (one salt)."""

	def __init__(self, salt: str):
		self.salt = salt.encode()
		self.produced: set[str] = set()  # masks already given out: a mask is never masked again

	def _h(self, kind: str, value) -> str:
		norm = str(value).strip().lower() if kind in ("email", "party", "person") else str(value).strip()
		return hmac.new(self.salt, f"{kind}:{norm}".encode(), hashlib.sha256).hexdigest()

	def _digits(self, kind: str, value, n: int) -> str:
		return str(int(self._h(kind, value), 16))[-n:].rjust(n, "0")

	def _letters(self, kind: str, value, n: int) -> str:
		h = int(self._h(kind, value), 16)
		out = []
		for _ in range(n):
			h, r = divmod(h, 26)
			out.append(string.ascii_uppercase[r])
		return "".join(out)

	def party(self, value) -> str:
		return f"Party {self._h('party', value)[:10]}"

	def person(self, value) -> str:
		return f"Person {self._h('person', value)[:8]}"

	def email(self, value) -> str:
		return f"{self._h('email', value)[:12]}@example.invalid"

	def phone(self, value) -> str:
		return f"+91 9{self._digits('phone', value, 9)}"

	def address(self, value) -> str:
		return f"Address {self._h('address', value)[:10]}"

	def pan(self, value) -> str:
		v = str(value).strip().upper()
		entity = (
			v[3] if len(v) == 10 and v[3].isalpha() else "P"
		)  # the holder type (person, company...) is kept
		letters = self._letters("pan", v, 4)
		return f"{letters[:3]}{entity}{letters[3]}{self._digits('pan', v, 4)}{self._letters('pan-end', v, 1)}"

	def gstin(self, value) -> str:
		v = str(value).strip().upper()
		if len(v) != 15:
			return self.text(value)
		first14 = f"{v[:2]}{self.pan(v[2:12])}{v[12]}Z"  # the state code and entity number are kept
		return first14 + gstin_check_char(first14)

	def aadhaar(self, value) -> str:
		return "9" + self._digits("aadhaar", value, 11)

	def bank(self, value) -> str:
		v = str(value).strip()
		return self._digits("bank", v, max(9, min(18, len(v))))

	def ifsc(self, value) -> str:
		v = str(value).strip().upper()
		return (v[:4] if len(v) >= 4 else "XXXX") + "0" + self._digits("ifsc", v, 6)

	def username(self, value) -> str:
		return f"user_{self._h('username', value)[:10]}"

	def text(self, value) -> str:
		return f"Masked {self._h('text', value)[:10]}"

	def factor(self, key) -> float:
		"""A salary scale between 0.6 and 1.4, one per employee."""
		return 0.6 + (int(self._h("salary", key), 16) % 8001) / 10000

	def mask(self, kind: str, value) -> str:
		if str(value) in self.produced:
			return str(value)
		masked = getattr(self, kind)(value)
		self.produced.add(masked)
		return masked


def field_kind(fieldname: str, fieldtype: str, doctype: str | None = None) -> str | None:
	if fieldtype not in TEXT_TYPES:
		return None
	if (doctype, fieldname) in DOCTYPE_FIELD_KINDS:
		return DOCTYPE_FIELD_KINDS[(doctype, fieldname)]
	if fieldname in FIELD_KINDS:
		return FIELD_KINDS[fieldname]
	if GSTIN_FIELD.search(fieldname):
		return "gstin"
	if AADHAAR_FIELD.search(fieldname):
		return "aadhaar"
	return None


def personal_fields() -> list[tuple[str, str, str]]:
	"""(DocType, field, kind) for every table field holding personal data, standard and custom fields alike."""
	out = []
	for dt in frappe.get_all("DocType", filters={"issingle": 0, "is_virtual": 0}, pluck="name"):
		if not frappe.db.table_exists(dt):
			continue
		columns = set(frappe.db.get_table_columns(dt))
		for df in frappe.get_meta(dt).fields:
			kind = field_kind(df.fieldname, df.fieldtype, dt)
			if kind and df.fieldname in columns:
				out.append((dt, df.fieldname, kind))
	return sorted(set(out))


def secret_fields() -> list[tuple[str, str]]:
	"""Plain (non-Password) fields that look like secrets: Password fields are in __Auth and go with it."""
	out = []
	for dt in frappe.get_all("DocType", filters={"issingle": 0, "is_virtual": 0}, pluck="name"):
		if not frappe.db.table_exists(dt):
			continue
		columns = set(frappe.db.get_table_columns(dt))
		for df in frappe.get_meta(dt).fields:
			if (
				df.fieldtype in ("Data", "Small Text", "Text", "Long Text")
				and SECRET_FIELD.search(df.fieldname)
				and df.fieldname in columns
			):
				out.append((dt, df.fieldname))
	return sorted(set(out))


# ---- step 3: credentials ------------------------------------------------------------------------------------------


def remove_credentials() -> dict:
	report = {}
	frappe.db.sql("delete from `__Auth` where not (doctype = 'User' and fieldname = 'password')")
	report["stored secrets deleted"] = frappe.db.sql("select row_count()")[0][0]
	users = [u for u in frappe.get_all("User", pluck="name") if u not in KEEP_USERS]
	from frappe.utils.password import update_password

	for user in users:
		update_password(user, secrets.token_urlsafe(24), logout_all_sessions=False)
	frappe.db.sql("update `tabUser` set api_key = null where name not in %s", (KEEP_USERS,))
	report["user passwords replaced"] = len(users)
	if frappe.db.table_exists("Email Account"):
		frappe.db.sql(
			"update `tabEmail Account` set enable_incoming = 0, enable_outgoing = 0, "
			"default_incoming = 0, default_outgoing = 0"
		)
	cleared = 0
	for dt, field in secret_fields():
		frappe.db.sql(
			f"update `tab{dt}` set `{field}` = null where `{field}` is not null and `{field}` != ''"
		)
		cleared += frappe.db.sql("select row_count()")[0][0]
	report["secret-like fields emptied"] = cleared
	return report


# ---- step 4: personal data ----------------------------------------------------------------------------------------


def _rename(dt: str, old: str, new: str) -> None:
	if old != new and not frappe.db.exists(dt, new):
		frappe.rename_doc(dt, old, new, force=True, show_alert=False, rebuild_search=False)


def rename_records(m: Masker) -> dict:
	"""Records whose name is a person's or a party's name get a masked name; their links follow."""
	report = {}
	for dt, field, kind in RENAMED:
		if not frappe.db.table_exists(dt):
			continue
		count = 0
		for name, value in frappe.db.sql(f"select name, `{field}` from `tab{dt}`"):
			if value and name.strip().lower() == str(value).strip().lower():
				_rename(dt, name, m.mask(kind, value))
				count += 1
		report[f"{dt} renamed"] = count
	for dt in ("Contact", "Address"):
		count = 0
		for (name,) in frappe.db.sql(f"select name from `tab{dt}`"):
			suffix = ""
			if dt == "Address":
				suffix = "-" + (frappe.db.get_value("Address", name, "address_type") or "Other")
			_rename(dt, name, f"{dt} {m._h(dt, name)[:10]}{suffix}")
			count += 1
		report[f"{dt} renamed"] = count
	users = [u for u in frappe.get_all("User", pluck="name") if u not in KEEP_USERS]
	mapping = {u: m.email(u) for u in users}
	for old, new in mapping.items():
		_rename("User", old, new)
	if mapping:  # who made and changed each record: not Link fields, so rename_doc leaves them
		case = " ".join("when %s then %s" for _ in mapping)
		args = [x for pair in mapping.items() for x in pair]
		for dt in frappe.get_all("DocType", filters={"issingle": 0, "is_virtual": 0}, pluck="name"):
			if frappe.db.table_exists(dt):
				for col in ("owner", "modified_by"):
					frappe.db.sql(
						f"update `tab{dt}` set `{col}` = case `{col}` {case} end where `{col}` in %s",
						(*args, tuple(mapping)),
					)
	report["User renamed"] = len(mapping)
	return report


def mask_fields(m: Masker) -> dict:
	changed = 0
	for dt, field, kind in personal_fields():
		values = frappe.db.sql(
			f"select distinct `{field}` from `tab{dt}` where `{field}` is not null and `{field}` != ''"
		)
		for (value,) in values:
			masked = m.mask(kind, value)
			if masked != value:
				frappe.db.sql(f"update `tab{dt}` set `{field}` = %s where `{field}` = %s", (masked, value))
				changed += frappe.db.sql("select row_count()")[0][0]
	# A record's title usually repeats its party's name.
	for dt in frappe.get_all("DocType", filters={"issingle": 0, "is_virtual": 0}, pluck="name"):
		meta = frappe.get_meta(dt)
		if (
			frappe.db.table_exists(dt)
			and meta.has_field("title")
			and (
				meta.has_field("customer_name")
				or meta.has_field("supplier_name")
				or meta.has_field("party_name")
				or meta.has_field("employee_name")
			)
		):
			for (value,) in frappe.db.sql(
				f"select distinct title from `tab{dt}` where title is not null and title != ''"
			):
				frappe.db.sql(
					f"update `tab{dt}` set title = %s where title = %s", (m.mask("party", value), value)
				)
	return {"personal fields masked": changed}


def scale_salaries(m: Masker) -> dict:
	scaled = 0
	for dt in SALARY_DOCTYPES:
		if not frappe.db.table_exists(dt):
			continue
		meta = frappe.get_meta(dt)
		cols = [
			df.fieldname
			for df in meta.fields
			if df.fieldtype == "Currency" and df.fieldname in set(frappe.db.get_table_columns(dt))
		]
		if dt == "Employee":
			cols = [c for c in cols if c == "ctc"]
		if not cols:
			continue
		key = "employee" if meta.has_field("employee") else "name"
		for name, employee in frappe.db.sql(f"select name, `{key}` from `tab{dt}`"):
			f = m.factor(employee or name)
			frappe.db.sql(
				f"update `tab{dt}` set "
				+ ", ".join(f"`{c}` = round(`{c}` * {f:.4f}, 2)" for c in cols)
				+ " where name = %s",
				(name,),
			)
			scaled += 1
	for child, parent in SALARY_CHILDREN.items():
		if not frappe.db.table_exists(child) or not frappe.db.table_exists(parent):
			continue
		cols = [df.fieldname for df in frappe.get_meta(child).fields if df.fieldtype == "Currency"]
		for slip, employee in frappe.db.sql(f"select name, employee from `tab{parent}`"):
			f = m.factor(employee)
			frappe.db.sql(
				f"update `tab{child}` set "
				+ ", ".join(f"`{c}` = round(`{c}` * {f:.4f}, 2)" for c in cols)
				+ " where parent = %s and parenttype = %s",
				(slip, parent),
			)
	return {"salary records scaled": scaled}


CORE_CONNECTION_FIELDS = ("core_url", "adapter_key_id", "core_key_id", "core_public_key")


def disconnect_core() -> dict:
	"""A staging copy must not talk to production's Core: forget where Core is and which keys the pair uses. The adapter's private key
	lives in `__Auth` and is removed with the other stored secrets; the settings are a Single DocType, which the loops over
	ordinary DocTypes skip."""
	from sarathi_erp_adapter import core_auth

	cleared = 0
	for field in CORE_CONNECTION_FIELDS:
		if frappe.db.get_single_value(core_auth.SETTINGS, field):
			frappe.db.set_single_value(core_auth.SETTINGS, field, "")
			cleared += 1
	return {"Core connection fields emptied": cleared}


def delete_logs() -> dict:
	deleted = 0
	for dt in DELETED_TABLES:
		if frappe.db.table_exists(dt):
			frappe.db.sql(f"delete from `tab{dt}`")
			deleted += frappe.db.sql("select row_count()")[0][0]
	for table in (
		"__global_search",
		"__UserSettings",
	):  # copies of titles and names, rebuilt by Frappe on use
		if frappe.db.sql("show tables like %s", table):
			frappe.db.sql(f"delete from `{table}`")
			deleted += frappe.db.sql("select row_count()")[0][0]
	return {"log and text rows deleted": deleted}


def sanitize(salt: str | None = None) -> dict:
	"""Steps 3 and 4 of section 12.4 on the current site, committed at the end. Raises Refused on a site that is not a
	paused, muted staging copy in maintenance mode."""
	missing = missing_flags(frappe.conf)
	if missing:
		raise Refused(
			f"{frappe.local.site} is not a paused staging copy; missing in site_config.json: "
			+ ", ".join(missing)
		)
	m = Masker(salt or secrets.token_hex(16))
	frappe.flags.in_migrate = True  # no hooks that send or queue anything while records are renamed
	report = {}
	report.update(remove_credentials())
	report.update(disconnect_core())
	report.update(rename_records(m))
	report.update(mask_fields(m))
	report.update(scale_salaries(m))
	report.update(delete_logs())
	frappe.db.commit()
	frappe.clear_cache()
	return report
