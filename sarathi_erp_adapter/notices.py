# SPDX-License-Identifier: GPL-3.0-only
"""Source code and Open-source notices links on every site (story P1-12, architecture section 8.3).

Every site shows two links, in the desk About dialog and in the website footer:

- **Source code**: the public release page of this repository for the running release. Its assets list every app in the
  image at its exact tag, with the build recipe (architecture section 8.2).
- **Open-source notices**: that release's `THIRD-PARTY-NOTICES.md` asset.

The running release is read from the image: the image build sets the environment variable `SARATHI_RELEASE` (story P1-18).
Nothing is stored in the database, so a new image shows its own release the moment it runs. Without the variable (a
development bench) the site says "development" and links to the source branch and the list of releases.

Website pages are cached for guests; `bench migrate`, which every deploy of a new image runs, clears that cache, so the
footer shows the new release at once.
"""

import os
import re
from html import escape

import frappe

REPO = "https://github.com/Sarathi-AI-Labs/sarathi_erp_adapter"
DEVELOPMENT = "development"
NOTICES_FILE = "THIRD-PARTY-NOTICES.md"
# A release tag such as v2026.12.0. Anything else is ignored rather than put into a link.
_RELEASE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def release() -> str:
	value = os.environ.get("SARATHI_RELEASE", "").strip()
	return value if _RELEASE.fullmatch(value) else DEVELOPMENT


def links() -> dict:
	from sarathi_erp_adapter import privacy

	current = release()
	if current == DEVELOPMENT:
		base = {"release": current, "source_url": f"{REPO}/tree/develop", "notices_url": f"{REPO}/releases"}
	else:
		base = {
			"release": current,
			"source_url": f"{REPO}/releases/tag/{current}",
			"notices_url": f"{REPO}/releases/download/{current}/{NOTICES_FILE}",
		}
	return {
		**base,
		**privacy.get(),
	}  # the customer's privacy notice and grievance contact, empty when not set (story P7-05)


@frappe.whitelist(allow_guest=True, methods=["GET"])
def get_links() -> dict:
	"""The links and the running release, for anyone (no login needed)."""
	return links()


def boot_session(bootinfo) -> None:
	"""Desk boot: the About dialog reads `frappe.boot.sarathi_links` (public/js/about.js)."""
	bootinfo.sarathi_links = links()


def footer_links_html() -> str:
	data = {key: escape(value, quote=True) for key, value in links().items()}
	privacy = ""
	if data["privacy_notice_url"]:
		privacy += (
			f' · <a href="{data["privacy_notice_url"]}" rel="noopener" target="_blank">Privacy notice</a>'
		)
	if data["grievance_contact"]:
		contact = (
			f'<a href="{data["grievance_url"]}">{data["grievance_contact"]}</a>'
			if data["grievance_url"]
			else data["grievance_contact"]
		)
		privacy += f" · Grievance contact: {contact}"
	return (
		'<span class="sarathi-source-links">'
		f'<a href="{data["source_url"]}" rel="noopener" target="_blank">Source code</a> · '
		f'<a href="{data["notices_url"]}" rel="noopener" target="_blank">Open-source notices</a> · '
		f"Release {data['release']}"
		f"{privacy}"
		"</span>"
	)


def update_website_context(context) -> dict:
	"""Website pages (login included): append the links to the footer text set by branding (P1-07)."""
	footer = context.get("footer_powered") or ""
	return {"footer_powered": f"{footer} {footer_links_html()}".strip()}
