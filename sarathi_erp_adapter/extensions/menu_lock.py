# SPDX-License-Identifier: GPL-3.0-only
"""The side menus, docks and workspaces of apps that the client's plan does not include are left out (P9-06).

Frappe builds all of them from the modules a user may see, `User.get_blocked_modules()`. This only hides; the refusal is in
`hr_only.py`. Nothing is stored, so a change of plan shows the menus again."""


class SarathiMenuLockMixin:
	def get_blocked_modules(self):
		from sarathi_erp_adapter import hr_only

		blocked = super().get_blocked_modules()
		if self.name == "Administrator" or not hr_only.active():
			return blocked
		return [*blocked, *hr_only.modules()]
