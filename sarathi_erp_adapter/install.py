# SPDX-License-Identifier: GPL-3.0-only
"""Install and migrate entry points (hooks `after_install` and `after_migrate`).

Both call the same idempotent `setup()`: running it twice on the same site must change nothing. Each step is its own small module with an idempotent `apply()`: branding (P1-07), Custom
Fields (P1-08), roles (P1-10), the plan (P1-11) and Print Settings (P1-13).
"""


def setup() -> None:
	"""Bring a site's Sarathi configuration to the state this version of the adapter expects."""
	from sarathi_erp_adapter import (
		audit_trail,
		branding,
		clients_admin,
		custom_fields,
		flow_off,
		minors,
		my_modules,
		plans,
		print_settings,
		privacy,
		roles,
		service_user,
	)

	branding.apply()
	custom_fields.apply()
	roles.apply()
	service_user.apply()  # needs the role above (P4-12)
	plans.apply()
	print_settings.apply()
	my_modules.apply()  # the entry in the user menu (P8-06)
	audit_trail.apply()  # the books' audit trail is always on (P7-02)
	minors.apply()  # guardian-consent fields on Employee (P7-07)
	privacy.apply()  # privacy notice and grievance contact fields on Website Settings (P7-05)
	clients_admin.apply()  # two-step login on the admin site of a server with several clients (P9-10)
	flow_off.apply()  # Frappe's own hooks have just started it (P8-13)


def after_install() -> None:
	from sarathi_erp_adapter import india_defaults

	setup()
	india_defaults.apply()  # new sites only: later customer choices are kept (P7-04)


def after_migrate() -> None:
	setup()
