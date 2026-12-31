# SPDX-License-Identifier: GPL-3.0-only
"""Reports of record types that the client's plan does not include are refused (P9-06).

Every way to run or export a report asks `Report.is_permitted()`. A report made of SQL reads the tables itself, so blocking the
record type alone would leave it open."""


class SarathiReportLockMixin:
	def is_permitted(self):
		from sarathi_erp_adapter import hr_only

		allowed = super().is_permitted()
		return False if hr_only.report_blocked(self.name) else allowed
