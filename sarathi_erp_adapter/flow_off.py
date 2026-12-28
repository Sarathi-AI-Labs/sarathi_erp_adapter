# SPDX-License-Identifier: GPL-3.0-only
"""Frappe's Flow helper stays off (decision P5-11: Sarathi Core is the assistant; story P8-13).

Since 16.68 Frappe starts `flow serve` by itself after every install and every `bench migrate`, and it then runs until the container
restarts: about 70 MiB for a feature that is not offered. Our setup runs after Frappe's own hooks and stops it with Frappe's own function.
"""


def apply() -> None:
	try:
		from frappe.flow.daemon import lifecycle

		lifecycle.stop()
	except Exception as exc:  # an unused helper is never a reason to fail an update
		print(f"Frappe's Flow helper could not be stopped; it ends at the next restart: {exc}")
