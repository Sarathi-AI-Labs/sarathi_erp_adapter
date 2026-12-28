# SPDX-License-Identifier: GPL-3.0-only
"""The web server loads the shared code once, before it splits into processes (story P8-12).
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_web_server"""

import json
import subprocess
import sys

import frappe
from frappe.tests import UnitTestCase

from sarathi_erp_adapter import web_server

# A fresh interpreter, as the web server is at its start. It answers what loading the code did to the process.
PROBE = """
import json, os, sys
import frappe.app
from sarathi_erp_adapter import web_server
before = {os.readlink(f"/proc/self/fd/{f}") for f in os.listdir("/proc/self/fd") if os.path.lexists(f"/proc/self/fd/{f}")}
missing = web_server.load_shared_code()
after = {os.readlink(f"/proc/self/fd/{f}") for f in os.listdir("/proc/self/fd") if os.path.lexists(f"/proc/self/fd/{f}")}
print(json.dumps({"threads": len(os.listdir("/proc/self/task")), "missing": missing, "site": getattr(frappe.local, "site", None),
	"sockets": [f for f in after - before if f.startswith("socket:")], "loaded": sorted(set(web_server.SHARED) & set(sys.modules))}))
"""


class TestWebServer(UnitTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		out = subprocess.run(
			[sys.executable, "-W", "ignore", "-c", PROBE],
			capture_output=True, text=True, timeout=120, cwd=frappe.utils.get_bench_path() + "/sites",
		)  # fmt: skip
		assert out.returncode == 0, out.stderr[-2000:]
		cls.said = json.loads(out.stdout.splitlines()[-1])

	def test_a_process_that_will_split_has_one_thread_and_no_connection(self):
		"""A lock held by another thread, or a shared database connection, would break the processes made from it."""
		self.assertEqual(self.said["threads"], 1)
		self.assertEqual(self.said["sockets"], [])
		self.assertIsNone(self.said["site"])

	def test_only_code_of_apps_that_are_not_here_is_missing(self):
		"""A name an upgrade renamed shows up here, and only here: the web server itself carries on without it."""
		here = set(frappe.get_all_apps(with_internal_apps=True))
		apps = {"crm", "helpdesk", "hrms", "raven", "telephony", "whatsapp"}
		for name in self.said["missing"]:
			self.assertIn(name.split(".")[0], apps - here, name)
		self.assertGreater(len(self.said["loaded"]), 10)

	def test_a_missing_name_never_stops_the_web_server(self):
		self.assertEqual(web_server.load_shared_code(["no_such_app.api", "json"]), ["no_such_app.api"])
