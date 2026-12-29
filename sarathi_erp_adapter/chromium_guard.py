# SPDX-License-Identifier: GPL-3.0-only
"""Clear the Chromium a killed background job left behind (P8-02).

Frappe closes Chromium when a print ends. A job that is killed halfway (a timeout, too little memory) never gets there: its
Chromium, 3 processes with about 160 MB, stays in the worker's container with process 1 as parent. Frappe clears such orphans only
before it starts the next Chromium, which can take days. So every background job, of any kind, clears them first (`before_job`).

Only headless Chromium whose parent is gone, older than a minute, is touched: a print in progress always has a living parent.
"""

import os
import time

import psutil

MIN_AGE_S = 60
_NAMES = ("chromium", "chrome", "headless_shell")


def _is_orphan(process) -> bool:
	if process.ppid() != 1 or time.time() - process.create_time() < MIN_AGE_S:
		return False
	command = process.cmdline()
	return bool(command) and os.path.basename(command[0]).startswith(_NAMES) and "--headless" in command


def orphans(processes) -> list:
	found = []
	for process in processes:
		try:
			if _is_orphan(process):
				found.append(process)
		except psutil.Error:  # it ended just now, or it is not ours
			continue
	return found


def _kill(process) -> None:
	try:
		process.kill()
	except psutil.Error:
		pass


def sweep(**_kwargs) -> int:
	"""Kill orphans with their helpers; returns how many there were. Never raises: a job must not fail over this."""
	try:
		found = orphans(psutil.process_iter())
		for process in found:
			helpers = process.children(recursive=True)
			for each in (*helpers, process):
				_kill(each)
		return len(found)
	except (psutil.Error, OSError):
		return 0
