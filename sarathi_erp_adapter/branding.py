# SPDX-License-Identifier: GPL-3.0-only
"""Sarathi Business Cloud branding (story P1-07, architecture section 8.4).

The product is called Sarathi Business Cloud. Frappe's trademark policy allows truthful statements such as "built on ERPNext" but not
their marks in our product name, logo or domains, and nothing may suggest sponsorship or affiliation. `apply()` sets the
name, logo, favicon, splash and footer through the standard settings documents, and only saves a document when a value
differs, so running it again changes nothing.
"""

import frappe

from sarathi_erp_adapter import singles

APP = "sarathi_erp_adapter"
PRODUCT = "Sarathi Business Cloud"
COMPANY = "Sarathi AI Labs"
IMAGES = f"/assets/{APP}/images"
LOGO = f"{IMAGES}/sarathi-business-cloud-logo.svg"
FAVICON = f"{IMAGES}/sarathi-business-cloud-favicon.svg"
CSS = f"/assets/{APP}/css/sarathi_brand.css"
SPLASH = f"{IMAGES}/sarathi-business-cloud-splash.svg"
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
	"System Settings": {
		"app_name": PRODUCT,
		"otp_issuer_name": PRODUCT,
		"disable_standard_email_footer": 1,  # "Sent via ERPNext" under emails
	},
}


def apply() -> None:
	singles.apply(WANTED)


def website_css(context) -> dict:
	"""`update_website_context` hook: the brand colours on website pages, login included. A customer who chose their own Website
	Theme keeps its colours."""
	theme = context.get("theme") or {}
	if theme.get("name") not in (None, "Standard"):
		return {}
	return {"web_include_css": [*(context.get("web_include_css") or []), CSS]}
