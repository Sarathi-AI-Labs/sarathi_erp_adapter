# SPDX-License-Identifier: GPL-3.0-only
"""Which capabilities a Frappe user may carry in a token to Core (story P4-14, architecture section 5.3). Pure data and logic.

The adapter decides; Core only enforces exact names. A role not listed gives nothing. `analytics:tenant` (tenant-wide totals) is
for roles that may see tenant-wide numbers, and is dropped for a user who has User Permissions on Company or Territory: such a
user may see only part of the data, and a tenant-wide aggregate would show the rest.
"""

MODULE_READS = ("forecasting:read", "planning:read", "agents:read", "analytics:read", "integrations:read")
TENANT_WIDE = "analytics:tenant"
RESTRICTING_DOCTYPES = ("Company", "Territory")

ROLE_CAPABILITIES: dict[str, tuple[str, ...]] = {
	"System Manager": (
		*MODULE_READS,
		"settings:read",
		"jobs:support",
		TENANT_WIDE,
	),  # jobs:support: the failed-jobs list for support (Core jobs/support.py)
	"Accounts Manager": ("analytics:read", TENANT_WIDE),
	"Accounts User": ("analytics:read",),
	"Stock Manager": ("forecasting:read", "planning:read", "analytics:read", TENANT_WIDE),
	"Stock User": ("forecasting:read", "planning:read"),
	"Manufacturing Manager": ("planning:read", "forecasting:read", "analytics:read", TENANT_WIDE),
	"Manufacturing User": ("planning:read",),
	"Desk User": ("agents:read",),  # the Sarathi Assistant: it answers only from records the user may see
	"Sales Manager": ("analytics:read",),
	"Purchase Manager": (
		"forecasting:read",
		"analytics:read",
		TENANT_WIDE,
	),  # the Reorder screen (P8-25): they decide what the company buys
}

SYSTEM_USER = "sarathi-adapter"
SYSTEM_CAPABILITIES = (
	"events:write",
	"reconcile:read",
	"ai:read",
)  # ai:read: the monitoring probe reads the AI budget (issue 212). Tokens for the adapter's own calls: server code only, never an endpoint
SERVICE_CAPABILITIES = ("snapshot:read",)  # what Core's service user presents to the adapter


def derive(roles, restricted: bool) -> list[str]:
	"""The sorted capabilities for a set of role names; `restricted` is True when the user has Company or Territory permissions."""
	caps: set[str] = set()
	for role in roles:
		caps.update(ROLE_CAPABILITIES.get(role, ()))
	if restricted:
		caps.discard(TENANT_WIDE)
	return sorted(caps)
