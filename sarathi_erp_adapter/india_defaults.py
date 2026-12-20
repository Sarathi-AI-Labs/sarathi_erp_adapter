# SPDX-License-Identifier: GPL-3.0-only
"""Indian defaults for a new site (story P7-04): India, INR, the April to March financial year, lakh/crore number format, IST, dd-mm-yyyy.

* `apply()` runs from `after_install` only. A customer who later chooses another date format keeps it: it is not forced on every migrate.
* `check()` is read-only. It returns a list of problems (empty = fine) and is what new-tenant and the tests use to prove a site is right.

Why: the Companies Act year runs 1 April to 31 March (s.2(41)); GST returns, TDS and e-invoices assume INR and that year.
Engineering's reading, not tax advice.
"""

import frappe

from sarathi_erp_adapter import singles

WANTED = {
	"System Settings": {
		"country": "India",
		"time_zone": "Asia/Kolkata",
		"number_format": "#,##,###.##",
		"date_format": "dd-mm-yyyy",
	},
}
CURRENCY = "INR"
FISCAL_YEAR_START = (4, 1)  # month, day


def apply() -> None:
	singles.apply(WANTED)
	if frappe.db.exists("Currency", CURRENCY) and not frappe.db.get_value("Currency", CURRENCY, "enabled"):
		frappe.db.set_value("Currency", CURRENCY, "enabled", 1)


def check() -> list[str]:
	problems = []
	for doctype, values in WANTED.items():
		for field, wanted in values.items():
			have = frappe.db.get_single_value(doctype, field)
			if have != wanted:
				problems.append(f"{doctype}.{field} is {have!r}, expected {wanted!r}")
	if frappe.db.exists("Currency", CURRENCY) and not frappe.db.get_value("Currency", CURRENCY, "enabled"):
		problems.append(f"currency {CURRENCY} is not enabled")
	for company, currency in frappe.get_all("Company", fields=["name", "default_currency"], as_list=True):
		if currency != CURRENCY:
			problems.append(f"Company {company} default currency is {currency!r}, expected {CURRENCY!r}")
	month, day = FISCAL_YEAR_START
	for name, start in frappe.get_all("Fiscal Year", fields=["name", "year_start_date"], as_list=True):
		if (start.month, start.day) != (month, day):
			problems.append(f"Fiscal Year {name} starts on {start}, expected 1 April")
	return problems


def verify() -> None:
	"""For `bench execute` (new-tenant): raise, so the command fails, when the site is not on the Indian defaults."""
	problems = check()
	if problems:
		frappe.throw("Not on the Indian defaults: " + "; ".join(problems))

