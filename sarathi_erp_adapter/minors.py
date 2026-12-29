# SPDX-License-Identifier: GPL-3.0-only
"""Employees under 18 (story P7-07). A child is anyone under 18 (DPDP Act 2023 s.2(f)); s.9 needs the verifiable consent of a parent or lawful guardian
before a child's data is processed, and the Fourth Schedule of the DPDP Rules 2025 has no exemption for employment. Under 14 may not be employed in
India (Child and Adolescent Labour (Prohibition and Regulation) Act 1986, as amended 2016, with narrow exceptions we do not support).

So an Employee born less than 18 years ago cannot be saved unless the guardian's consent is recorded (tick, date and reference), and under 14 cannot be
saved at all. We store the record; the customer, as Data Fiduciary, obtains and verifies the consent. Do not switch on location or biometric
attendance for these employees (s.9(3): no tracking or behavioural monitoring of children).
Engineering's reading of the Act, not legal advice (docs/legal/DECISIONS_AUDIT_PAYROLL_MINORS.md).
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import add_years, getdate, nowdate

ADULT_AGE = 18
MINIMUM_AGE = 14

FIELDS = {
	"Employee": [
		{
			"fieldname": "sarathi_guardian_section",
			"fieldtype": "Section Break",
			"label": "Guardian consent (Sarathi, DPDP s.9)",
			"collapsible": 1,
			"insert_after": "date_of_birth",
		},
		{
			"fieldname": "sarathi_guardian_consent",
			"fieldtype": "Check",
			"label": "Guardian consent recorded (needed under 18)",
			"no_copy": 1,
			"insert_after": "sarathi_guardian_section",
		},
		{
			"fieldname": "sarathi_guardian_consent_date",
			"fieldtype": "Date",
			"label": "Date of consent",
			"no_copy": 1,
			"insert_after": "sarathi_guardian_consent",
		},
		{
			"fieldname": "sarathi_guardian_consent_ref",
			"fieldtype": "Data",
			"label": "Consent reference (letter or document number)",
			"no_copy": 1,
			"insert_after": "sarathi_guardian_consent_date",
		},
	]
}


def apply() -> None:
	if not frappe.db.exists("DocType", "Employee"):
		return
	missing = {
		dt: [f for f in fields if not frappe.db.exists("Custom Field", f"{dt}-{f['fieldname']}")]
		for dt, fields in FIELDS.items()
	}
	missing = {dt: fields for dt, fields in missing.items() if fields}
	if missing:
		create_custom_fields(missing, update=True)


def validate(doc, method=None) -> None:
	"""doc_events `validate` on Employee."""
	if not doc.get("date_of_birth"):
		return  # Frappe's own mandatory check reports it
	dob = getdate(doc.date_of_birth)
	today = getdate(nowdate())
	if dob <= add_years(today, -ADULT_AGE):
		return
	if dob > add_years(today, -MINIMUM_AGE):
		frappe.throw(
			f"An employee must be at least {MINIMUM_AGE} years old (Child and Adolescent Labour Act).",
			title="Employee too young",
		)
	if not (
		doc.get("sarathi_guardian_consent")
		and doc.get("sarathi_guardian_consent_date")
		and doc.get("sarathi_guardian_consent_ref")
	):
		frappe.throw(
			"This employee is under 18. Record the parent or guardian's consent first: tick the box, and give its date and reference "
			"(DPDP Act s.9). Do not switch on location or biometric attendance for them.",
			title="Guardian consent needed",
		)
