# SPDX-License-Identifier: GPL-3.0-only
"""Web requests of a site that Sarathi hosts go to the internet only (story P9-27).

Several clients share such a server, and some settings of a site hold an address that Frappe then sends requests to, such as webhooks and
the SMS gateway. Here such a request cannot go to an address inside the server or its private network; Sarathi Core is the one exception.

The check sits where urllib3, which `requests` is built on, opens a connection. So it holds for every feature that uses it, for each step
of a redirect, and for a name that gives another address at the second lookup: the address that was really reached is checked again,
before anything is sent. Frappe does the same for requests from templates (`frappe.utils.safe_exec`). Nothing of Frappe or urllib3 is
edited: one function is wrapped, once per process, before the first request or job.

A customer's own server is left alone, since its webhooks may well go to another program in the office. Email servers, LDAP and other
connections that are not web requests are not covered; the services inside ask for a password of their own.
"""

import ipaddress
import socket

import frappe
from frappe.utils import cint

CORE = ("core", 8080)  # Sarathi Core on a hosting server; it answers only to signed requests


class Refused(OSError):
	"""An OSError, so that urllib3 and `requests` report it as a connection that failed, which every caller expects."""


def _check_address(ip: str) -> None:
	address = ipaddress.ip_address(ip.split("%")[0])
	address = getattr(address, "ipv4_mapped", None) or address
	if not address.is_global:
		raise Refused("Requests to addresses inside the server or a private network are not allowed")


def check(host: str, port: int) -> None:
	if (host, port) == CORE:
		return
	for found in socket.getaddrinfo(host.strip("[]"), port, type=socket.SOCK_STREAM):
		_check_address(found[4][0])


def _hosted() -> bool:
	return bool(cint((getattr(frappe.local, "conf", None) or {}).get("sarathi_hosted")))


def guard(**_kwargs) -> None:
	"""before_request and before_job hook."""
	from urllib3.util import connection

	original = connection.create_connection
	if getattr(original, "sarathi_guard", False):
		return

	def create_connection(address, *args, **kwargs):
		if not _hosted():
			return original(address, *args, **kwargs)
		check(*address)
		sock = original(address, *args, **kwargs)
		try:
			if tuple(address) != CORE:
				_check_address(sock.getpeername()[0])
		except BaseException:
			sock.close()
			raise
		return sock

	create_connection.sarathi_guard = True
	connection.create_connection = create_connection
