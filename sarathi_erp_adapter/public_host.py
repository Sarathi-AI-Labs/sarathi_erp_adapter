# SPDX-License-Identifier: GPL-3.0-only
"""The host of a request is the site's public address (story P9-19).

A site can have a name on the server that is not its address: the front door puts the site's name in the Host header, so that Frappe finds
the site. Frappe also builds addresses from that header, for one the page to go on to after signing in, and would send people to a name that
exists only on the server, and to http instead of https. The address comes from the site's own setting (`host_name`), never from a header that a visitor can write.
"""

from urllib.parse import urlsplit

import frappe


def use_public_host() -> None:
	"""before_request hook."""
	address = frappe.local.conf.get("host_name")
	request = frappe.local.request
	if not address or request.host.partition(":")[0] != frappe.local.site:
		return
	public = urlsplit(address if "//" in address else f"//{address}").netloc
	if public:
		request.host = public
		# Inside the server every request is plain http. Our front door writes this header, whatever a visitor sent.
		if request.headers.get("X-Forwarded-Proto") == "https":
			request.scheme = "https"
