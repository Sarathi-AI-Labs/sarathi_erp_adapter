# SPDX-License-Identifier: GPL-3.0-only
"""Frappe's Flow helper does not stay running (stories P5-11 and P8-13).
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_flow_off"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from frappe.flow.daemon import lifecycle
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import flow_off, install


class TestFlowOff(IntegrationTestCase):
	def test_an_install_or_update_leaves_no_helper_running(self):
		"""Frappe starts it in its own after_install and after_migrate, which run before ours."""
		self.addCleanup(lifecycle.stop)
		lifecycle.ensure_running()
		self.assertTrue(lifecycle.healthy())
		with patch.dict("os.environ", {"PATH": "/nowhere"}):  # the production image has no `ps`
			install.after_migrate()
		self.assertFalse(lifecycle.healthy())

	def test_it_is_harmless_when_nothing_runs(self):
		flow_off.apply()
		flow_off.apply()
		self.assertFalse(lifecycle.healthy())

	def test_another_process_with_the_same_number_is_left_alone(self):
		"""After a container restart the number in the old file can belong to anything, here to this test."""
		self.assertFalse(flow_off.is_helper(os.getpid()))
		with TemporaryDirectory() as folder:
			old = Path(folder) / "pid"
			old.write_text(str(os.getpid()))
			with patch.object(lifecycle, "pid_file", return_value=old), patch("os.kill") as kill:
				flow_off.apply()
		kill.assert_not_called()

	def test_a_helper_that_will_not_stop_does_not_stop_an_update(self):
		with patch.object(lifecycle, "pid_file", side_effect=OSError("no")), patch("builtins.print") as said:
			flow_off.apply()
		self.assertIn("Flow", said.call_args.args[0])
