# SPDX-License-Identifier: GPL-3.0-only
"""Privacy notice and grievance contact (story P7-05, architecture section 8.5; DPDP Act 2023).

The customer is the data fiduciary, so the customer writes their own privacy notice and names their own grievance contact. The
adapter gives them two fields on Website Settings and shows what they enter on the login page (website footer) and in the desk
About dialog. An empty field shows nothing. A link is shown only for a plain http(s) address; a grievance contact that holds an
email address becomes a mailto link, anything else is shown as text. Everything is escaped where it is put into a page.

Engineering's reading of the law, not legal advice: the lawyer's checklist is docs/legal/DPA_LAWYER_CHECKLIST.md in the platform repo.
"""

import re

import frappe

from sarathi_erp_adapter.custom_fields import _needs_saving

DOCTYPE = "Website Settings"
URL_FIELD = "sarathi_privacy_notice_url"
CONTACT_FIELD = "sarathi_grievance_contact"

FIELDS = [
	{
		"fieldname": "sarathi_privacy_section",
		"fieldtype": "Section Break",
		"label": "Privacy and grievance (DPDP Act)",
		"collapsible": 1,
	},
	{
		"fieldname": URL_FIELD,
		"fieldtype": "Data",
		"options": "URL",
		"label": "Privacy notice link",
		"description": "Your privacy notice (a page on your own website). Shown on the login page and in the About dialog. Leave empty to show nothing.",
	},
	{
		"fieldname": CONTACT_FIELD,
		"fieldtype": "Data",
		"label": "Grievance contact",
		"description": "Who a person writes to about their personal data: a name and an email address. Leave empty to show nothing.",
	},
]

_URL = re.compile(r"https?://[^\s\"'<>`\\]+")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def apply() -> None:
	"""Add the two fields. Safe to run again: a field that is already right is not saved."""
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	changed = [df for df in FIELDS if _needs_saving(DOCTYPE, df)]
	if changed:
		create_custom_fields({DOCTYPE: changed}, update=True)


def safe_url(value) -> str:
	value = (value or "").strip()
	return value if _URL.fullmatch(value) else ""


def get() -> dict:
	"""What to show: {"privacy_notice_url", "grievance_contact", "grievance_url"}; every empty one is an empty string."""
	if not frappe.get_meta(DOCTYPE).has_field(
		URL_FIELD
	):  # before the fields exist (a site that was not migrated yet)
		return {"privacy_notice_url": "", "grievance_contact": "", "grievance_url": ""}
	contact = (frappe.db.get_single_value(DOCTYPE, CONTACT_FIELD) or "").strip()
	email = _EMAIL.search(contact)
	return {
		"privacy_notice_url": safe_url(frappe.db.get_single_value(DOCTYPE, URL_FIELD)),
		"grievance_contact": contact,
		"grievance_url": f"mailto:{email.group(0)}" if email else "",
	}
