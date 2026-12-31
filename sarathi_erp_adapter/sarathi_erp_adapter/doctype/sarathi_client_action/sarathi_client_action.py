# SPDX-License-Identifier: GPL-3.0-only
from frappe.model.document import Document

from sarathi_erp_adapter.clients_admin import refuse_by_hand


class SarathiClientAction(Document):
	"""Written only by clients_admin.py."""

	def validate(self):
		refuse_by_hand()

	def before_rename(self, *args, **kwargs):
		refuse_by_hand()

	def on_trash(self):
		refuse_by_hand()
