# SPDX-License-Identifier: GPL-3.0-only
"""P9-27: where a hosted site may send web requests. Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_outgoing"""

import contextlib
import http.server
import socket
import threading
from unittest.mock import patch

import frappe
import requests
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import outgoing

PUBLIC = "93.184.216.34"


@contextlib.contextmanager
def server():
	"""A web server on this machine, and the paths that it was asked for."""
	asked = []

	class Handler(http.server.BaseHTTPRequestHandler):
		def do_GET(self):
			asked.append(self.path)
			self.send_response(200)
			self.end_headers()
			self.wfile.write(b"inside")

		do_POST = do_GET

		def log_message(self, *args):
			pass

	srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
	threading.Thread(target=srv.serve_forever, daemon=True).start()
	try:
		yield srv.server_port, asked
	finally:
		srv.shutdown()
		srv.server_close()


def names(*answers):
	"""Name lookups that give these addresses, one after the other."""
	left = list(answers)

	def getaddrinfo(host, port, *args, **kwargs):
		ip = left.pop(0) if len(left) > 1 else left[0]
		family = socket.AF_INET6 if ":" in ip else socket.AF_INET
		return [(family, socket.SOCK_STREAM, 6, "", (ip, port))]

	return patch("socket.getaddrinfo", getaddrinfo)


class TestOutgoing(IntegrationTestCase):
	def setUp(self):
		before = frappe.local.conf.get("sarathi_hosted")
		self.addCleanup(frappe.local.conf.__setitem__, "sarathi_hosted", before)
		frappe.local.conf["sarathi_hosted"] = 1
		outgoing.guard()

	def test_it_runs_before_every_request_and_every_job(self):
		for hook in ("before_request", "before_job"):
			self.assertIn("sarathi_erp_adapter.outgoing.guard", frappe.get_hooks(hook))

	def test_a_hosted_site_reaches_nothing_inside_the_server(self):
		with server() as (port, asked):
			for url in (
				f"http://127.0.0.1:{port}/",
				f"http://localhost:{port}/",
				f"http://2130706433:{port}/",
			):
				with self.subTest(url=url), self.assertRaises(requests.ConnectionError):
					requests.get(url, timeout=5)
		self.assertEqual(asked, [])

	def test_every_kind_of_inner_address_is_refused(self):
		for ip in (
			"10.0.0.5",
			"172.18.0.3",
			"192.168.1.1",
			"169.254.169.254",
			"100.64.0.1",
			"0.0.0.0",
			"::1",
			"fd00::5",
			"fe80::1",
			"::ffff:10.0.0.5",
		):
			with self.subTest(ip=ip), names(ip), self.assertRaises(outgoing.Refused):
				outgoing.check("name.example", 80)
		with names(PUBLIC):
			outgoing.check("name.example", 443)

	def test_a_name_that_changes_its_address_is_refused_before_anything_is_sent(self):
		with (
			server() as (port, asked),
			names(PUBLIC, "127.0.0.1"),
			self.assertRaises(requests.ConnectionError),
		):
			requests.post(f"http://name.example:{port}/", data="x", timeout=5)
		self.assertEqual(asked, [])

	def test_core_is_still_reached(self):
		with names("172.18.0.9"):
			outgoing.check("core", 8080)
			for host, port in (("core", 6379), ("core.example", 8080)):
				with self.subTest(host=host, port=port), self.assertRaises(outgoing.Refused):
					outgoing.check(host, port)

	def test_a_customers_own_server_may_use_its_own_network(self):
		frappe.local.conf["sarathi_hosted"] = 0
		with server() as (port, asked):
			self.assertEqual(requests.get(f"http://127.0.0.1:{port}/a", timeout=5).text, "inside")
		self.assertEqual(asked, ["/a"])

	def test_a_webhook_sends_nothing_inside_and_its_log_says_why(self):
		from frappe.integrations.doctype.webhook.webhook import enqueue_webhook

		with server() as (port, asked), patch("frappe.integrations.doctype.webhook.webhook.sleep"):
			hook = frappe.get_doc(
				{
					"doctype": "Webhook",
					"__newname": "P9-27 inside",
					"webhook_doctype": "ToDo",
					"webhook_docevent": "after_insert",
					"request_url": f"http://127.0.0.1:{port}/hook",
					"request_method": "POST",
					"enabled": 0,
				}
			).insert()
			todo = frappe.get_doc({"doctype": "ToDo", "description": "P9-27"}).insert()
			enqueue_webhook(todo, hook)
		self.assertEqual(asked, [])
		log = frappe.get_last_doc("Webhook Request Log", {"webhook": hook.name})
		self.assertIn("not allowed", log.error)
		self.assertFalse(log.response)
