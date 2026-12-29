# SPDX-License-Identifier: GPL-3.0-only
"""Frappe's Flow helper stays off (decision P5-11: Sarathi Core is the assistant; story P8-13).

Since 16.68 Frappe starts `flow serve` by itself after every install and every `bench migrate`, and it then runs until the container
restarts: about 70 MiB for a feature that is not offered. Our setup runs after Frappe's own hooks and stops it. Frappe's own stop
function calls the `ps` command, which the production image does not have, so the process is checked in /proc here.
"""

import os
import signal
import time
from pathlib import Path

WAIT_SECONDS = 5


def is_helper(pid: int) -> bool:
	try:
		words = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
	except OSError:
		return False
	return b"serve" in words and any(w.endswith(b"/flow") for w in words)  # a dead process has no words


def apply() -> None:
	try:
		from frappe.flow.daemon import lifecycle

		pid_file = lifecycle.pid_file()
		if not pid_file.exists():
			return
		pid = int(pid_file.read_text())
		for sig in (signal.SIGTERM, signal.SIGKILL):
			if not is_helper(pid):
				break
			os.kill(pid, sig)
			end = time.monotonic() + WAIT_SECONDS
			while is_helper(pid) and time.monotonic() < end:
				time.sleep(0.1)
		if not is_helper(pid):
			pid_file.unlink(missing_ok=True)
	except Exception as exc:  # an unused helper is never a reason to fail an update
		print(f"Frappe's Flow helper could not be stopped; it ends at the next restart: {exc}")
