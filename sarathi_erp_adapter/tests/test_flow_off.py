# SPDX-License-Identifier: GPL-3.0-only
"""Frappe's Flow helper does not stay running (stories P5-11 and P8-13).
Run: bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_flow_off"""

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
		install.after_migrate()
		self.assertFalse(lifecycle.healthy())

	def test_it_is_harmless_when_nothing_runs(self):
		flow_off.apply()
		flow_off.apply()
		self.assertFalse(lifecycle.healthy())

	def test_a_helper_that_will_not_stop_does_not_stop_an_update(self):
		with patch.object(lifecycle, "stop", side_effect=OSError("no")), patch("builtins.print") as said:
			flow_off.apply()
		self.assertIn("Flow", said.call_args.args[0])
