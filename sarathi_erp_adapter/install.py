# SPDX-License-Identifier: GPL-3.0-only
"""Install and migrate entry points (hooks `after_install` and `after_migrate`).

Both call the same idempotent `setup()`: running it twice on the same site must change nothing. Branding (P1-07), the Custom Fields (P1-08) and the roles (P1-10) are the first steps;
later stories add default settings here, each as its own small function called from `setup()`.
"""


def setup() -> None:
	"""Bring a site's Sarathi configuration to the state this version of the adapter expects."""
	from sarathi_erp_adapter import branding, custom_fields, roles

	branding.apply()
	custom_fields.apply()
	roles.apply()


def after_install() -> None:
	setup()


def after_migrate() -> None:
	setup()
