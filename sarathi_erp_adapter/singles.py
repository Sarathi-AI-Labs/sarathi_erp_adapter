# SPDX-License-Identifier: GPL-3.0-only
"""Idempotent values on single settings documents (Website Settings, Print Settings and the like).

`apply(wanted)` saves a document only when one of its values differs, so running setup on every migrate changes nothing
on a site that is already right (no new `modified`).
"""

import frappe


def apply(wanted: dict[str, dict]) -> None:
	for doctype, values in wanted.items():
		doc = frappe.get_single(doctype)
		changed = {field: value for field, value in values.items() if doc.get(field) != value}
		if changed:
			doc.update(changed)
			# On a fresh `new-site --install-app` the setup wizard has not run yet, so mandatory settings such as the
			# language are still empty; the wizard fills them in later.
			doc.flags.ignore_mandatory = True
			doc.save(ignore_permissions=True)
