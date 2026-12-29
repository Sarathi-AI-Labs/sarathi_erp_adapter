# SPDX-License-Identifier: GPL-3.0-only
"""Chromium left behind by a killed background job (P8-02)."""

import unittest
from unittest.mock import patch

import psutil

from sarathi_erp_adapter import chromium_guard, hooks

CHROMIUM = [
	"/usr/lib/chromium/chromium-headless-shell",
	"--remote-debugging-port=0",
	"--headless",
	"--no-sandbox",
]
NOW = 10_000


class Fake:
	def __init__(self, ppid=1, age=600, cmd=CHROMIUM, children=(), error=None):
		self._ppid, self._age, self._cmd, self._children, self._error = ppid, age, cmd, list(children), error
		self.killed = False

	def _get(self, value):
		if self._error:
			raise self._error
		return value

	def ppid(self):
		return self._get(self._ppid)

	def create_time(self):
		return NOW - self._age

	def cmdline(self):
		return self._cmd

	def children(self, recursive=False):
		return self._children

	def kill(self):
		if self._error:
			raise self._error
		self.killed = True


class TestChromiumGuard(unittest.TestCase):
	def setUp(self):
		clock = patch.object(chromium_guard.time, "time", return_value=NOW)
		clock.start()
		self.addCleanup(clock.stop)

	def test_only_old_headless_chromium_with_no_parent_is_an_orphan(self):
		keep_live = Fake(ppid=44)
		keep_young = Fake(age=5)
		keep_other = Fake(cmd=["python", "--headless"])
		keep_desktop = Fake(cmd=["/usr/lib/chromium/chromium"])
		keep_empty = Fake(cmd=[])
		orphan = Fake()
		found = chromium_guard.orphans([keep_live, keep_young, keep_other, keep_desktop, keep_empty, orphan])
		self.assertEqual(found, [orphan])

	def test_the_browser_frappe_downloads_counts_too(self):
		orphan = Fake(cmd=["/home/frappe/frappe-bench/chromium/chrome-linux/headless_shell", "--headless"])
		self.assertEqual(chromium_guard.orphans([orphan]), [orphan])

	def test_a_process_that_ended_or_is_not_ours_is_skipped(self):
		gone, foreign, orphan = (
			Fake(error=psutil.NoSuchProcess(1)),
			Fake(error=psutil.AccessDenied(2)),
			Fake(),
		)
		self.assertEqual(chromium_guard.orphans([gone, foreign, orphan]), [orphan])

	def test_sweep_kills_an_orphan_with_its_helpers(self):
		helper, ended = Fake(ppid=9), Fake(ppid=9, error=psutil.NoSuchProcess(3))
		orphan, live = Fake(children=[ended, helper]), Fake(ppid=44)
		with patch.object(chromium_guard.psutil, "process_iter", return_value=[orphan, live]):
			self.assertEqual(chromium_guard.sweep(method="any", kwargs={}, transaction_type="job"), 1)
		self.assertTrue(orphan.killed and helper.killed)
		self.assertFalse(live.killed)

	def test_sweep_never_stops_the_job(self):
		with patch.object(chromium_guard.psutil, "process_iter", side_effect=OSError("no /proc")):
			self.assertEqual(chromium_guard.sweep(), 0)

	def test_every_background_job_sweeps_first(self):
		self.assertIn("sarathi_erp_adapter.chromium_guard.sweep", hooks.before_job)
