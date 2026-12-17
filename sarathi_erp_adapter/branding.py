# SPDX-License-Identifier: GPL-3.0-only
"""Sarathi ERP branding (story P1-07, architecture section 8.4).

The product is called Sarathi ERP. Frappe's trademark policy allows truthful statements such as "built on ERPNext" but not
their marks in our product name, logo or domains, and nothing may suggest sponsorship or affiliation. `apply()` sets the
name, logo, favicon, splash and footer through the standard settings documents, and only saves a document when a value
differs, so running it again changes nothing.
"""

import frappe

APP = "sarathi_erp_adapter"
PRODUCT = "Sarathi ERP"
COMPANY = "Sarathi AI Labs"
IMAGES = f"/assets/{APP}/images"
LOGO = f"{IMAGES}/sarathi-erp-logo.svg"
FAVICON = f"{IMAGES}/sarathi-erp-favicon.svg"
SPLASH = f"{IMAGES}/sarathi-erp-splash.svg"
NON_AFFILIATION = (
	"ERPNext and Frappe are trademarks of Frappe Technologies Pvt. Ltd.; "
	"Sarathi AI Labs is not affiliated with or endorsed by Frappe."
)
FOOTER = f"{PRODUCT} is built on ERPNext. {NON_AFFILIATION}"

WANTED = {
	"Website Settings": {
		"app_name": PRODUCT,
		"app_logo": LOGO,
		"favicon": FAVICON,
		"splash_image": SPLASH,
		"copyright": COMPANY,
		"footer_powered": FOOTER,
		"show_footer_on_login": 1,
	},
	"Navbar Settings": {"app_logo": LOGO},
	"System Settings": {"app_name": PRODUCT},
}


def apply() -> None:
	for doctype, values in WANTED.items():
		doc = frappe.get_single(doctype)
		changed = {field: value for field, value in values.items() if doc.get(field) != value}
		if changed:
			doc.update(changed)
			# On a fresh `new-site --install-app` the setup wizard has not run yet, so mandatory settings such as the language
			# are still empty; the wizard fills them in later.
			doc.flags.ignore_mandatory = True
			doc.save(ignore_permissions=True)
