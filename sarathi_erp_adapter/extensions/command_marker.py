# SPDX-License-Identifier: GPL-3.0-only
"""Reference extension (story P1-09): a document marked as created by Sarathi Core must carry the ID of the command that
created it (architecture sections 5.4: every command has an idempotency key; the fields come from story P1-08).

Follow this file when you extend another DocType; the rules are in `extensions/__init__.py`.
"""

import frappe
from frappe import _


class SarathiCommandMarkerMixin:
	def validate(self):
		super().validate()  # the standard controller, and any other app's extension, run first
		if self.get("sarathi_created_by_core") and not self.get("sarathi_command_id"):
			frappe.throw(_("A document created by Sarathi Core needs its Sarathi Command ID."))
