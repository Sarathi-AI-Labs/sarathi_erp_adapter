# SPDX-License-Identifier: GPL-3.0-only
"""Frappe hooks of the Sarathi ERP adapter.

Every Sarathi change inside Frappe lives in this app (architecture sections 3.1 and 4.3). Keep this file in sections, in
this order, and keep it free of anything that is not a hook. Changes are made like this:

* new behaviour on an existing DocType: `extend_doctype_class` (never `override_doctype_class` without a decision record)
* Custom Fields and Property Setters: Python, in `install.after_install` and `install.after_migrate` (idempotent)
* Workflows, Print Formats, Reports, Workspaces: `fixtures`, filtered by explicit names that start with "Sarathi"
* no Server Scripts and no Client Scripts typed in the UI
"""

# Identity
# --------
app_name = "sarathi_erp_adapter"
app_title = "Sarathi ERP Adapter"
app_publisher = "Sarathi-AI-Labs"
app_description = "Sarathi changes inside Frappe and ERPNext"
app_email = "noreply@sarathi-ai-labs.invalid"
app_license = "gpl-3.0"

# Branding (story P1-07)
# ----------------------
# The name, favicon, splash and footer are settings documents, set by `branding.apply()` from `install.setup()`.
app_logo_url = "/assets/sarathi_erp_adapter/images/sarathi-business-cloud-logo.svg"
app_include_js = [
	"/assets/sarathi_erp_adapter/js/about.js",
	"/assets/sarathi_erp_adapter/js/switched_off.js",
	"/assets/sarathi_erp_adapter/js/brand.js",
]
# Brand colours: the desk and emails here, website pages through `branding.website_css` (a customer's own theme wins).
app_include_css = "/assets/sarathi_erp_adapter/css/sarathi_brand.css"
email_css = "/assets/sarathi_erp_adapter/css/sarathi_email.css"

# The Sarathi AI icon on the home page (P8-25). The name must be this app's: Frappe looks an app's page up by it.
add_to_apps_screen = [
	{
		"name": "sarathi_erp_adapter",
		"logo": "/assets/sarathi_erp_adapter/images/sarathi-ai.svg",
		"title": "Sarathi AI",
		"route": "/desk/sarathi-ai",
		"has_permission": "sarathi_erp_adapter.sarathi_ai.has_app_permission",
	}
]

# Source code and Open-source notices links (P1-12): the About dialog reads them from the boot, the website footer from
# the page context. The running release comes from the image (SARATHI_RELEASE), never from the database.
boot_session = [
	"sarathi_erp_adapter.notices.boot_session",
	"sarathi_erp_adapter.modules_state.hide_from_boot",
	"sarathi_erp_adapter.hr_only.hide_from_boot",
	"sarathi_erp_adapter.client_apps.boot_session",
]
update_website_context = [
	"sarathi_erp_adapter.notices.update_website_context",
	"sarathi_erp_adapter.branding.website_css",
]

# Install and migrate
# -------------------
# Both run on every fresh site and on every migrate, so everything they call must be safe to run again.
after_install = "sarathi_erp_adapter.install.after_install"
after_migrate = "sarathi_erp_adapter.install.after_migrate"

# DocType behaviour
# -----------------
# Mixins, never override_doctype_class. The pattern is in sarathi_erp_adapter/extensions/__init__.py.
extend_doctype_class = {
	"Sales Invoice": "sarathi_erp_adapter.extensions.command_marker.SarathiCommandMarkerMixin",
	"Purchase Order": "sarathi_erp_adapter.extensions.command_marker.SarathiCommandMarkerMixin",
	"Work Order": "sarathi_erp_adapter.extensions.command_marker.SarathiCommandMarkerMixin",
	"Report": "sarathi_erp_adapter.extensions.report_lock.SarathiReportLockMixin",
	"User": "sarathi_erp_adapter.extensions.menu_lock.SarathiMenuLockMixin",
}
# The outbox (P4-01): one event row per change, in the same transaction as the document.
doc_events = {
	"*": {"before_submit": "sarathi_erp_adapter.command_modes.block_command_submit"},
	# Shared dashboards change only through product updates (P10-02).
	("Dashboard Chart", "Number Card", "Dashboard"): {
		"before_insert": "sarathi_erp_adapter.dashboard_lock.refuse",
		"validate": "sarathi_erp_adapter.dashboard_lock.refuse",
		"before_rename": "sarathi_erp_adapter.dashboard_lock.refuse",
		"on_trash": "sarathi_erp_adapter.dashboard_lock.refuse",
	},
	("Workspace", "Custom Workspace"): {
		"before_insert": "sarathi_erp_adapter.dashboard_lock.refuse_page",
		"validate": "sarathi_erp_adapter.dashboard_lock.refuse_page",
		"before_rename": "sarathi_erp_adapter.dashboard_lock.refuse_page",
		"on_trash": "sarathi_erp_adapter.dashboard_lock.refuse_page",
	},
	(
		"Dashboard Chart Link",
		"Number Card Link",
		"Dashboard Chart Field",
		"Has Role",
		"Workspace Number Card",
		"Workspace Chart",
		"Workspace Shortcut",
		"Workspace Link",
	): {
		"before_insert": "sarathi_erp_adapter.dashboard_lock.refuse_row",
		"validate": "sarathi_erp_adapter.dashboard_lock.refuse_row",
		"on_trash": "sarathi_erp_adapter.dashboard_lock.refuse_row",
	},
	"Sales Invoice": {
		"on_submit": "sarathi_erp_adapter.outbox.invoice_submitted",
		"on_cancel": "sarathi_erp_adapter.outbox.invoice_cancelled",
	},
	"Purchase Invoice": {
		"on_submit": "sarathi_erp_adapter.outbox.invoice_submitted",
		"on_cancel": "sarathi_erp_adapter.outbox.invoice_cancelled",
	},
	"Stock Entry": {"on_submit": "sarathi_erp_adapter.outbox.stock_entry_submitted"},
	"Work Order": {"on_update": "sarathi_erp_adapter.outbox.work_order_updated"},
	# The audit trail of the books cannot be switched off or deleted (Companies (Accounts) Rules 2014, rule 3(1); P7-02).
	"Property Setter": {
		"validate": "sarathi_erp_adapter.audit_trail.refuse_property_change",
		"on_trash": "sarathi_erp_adapter.audit_trail.refuse_property_delete",
	},
	# Employees under 18 need a recorded guardian consent (DPDP Act s.9; P7-07).
	"Employee": {"validate": "sarathi_erp_adapter.minors.validate"},
	# On a hosted site, nothing that the client sets up acts as Administrator (P9-28).
	"Scheduled Job Type": {"validate": "sarathi_erp_adapter.hosted_admin.check_job"},
	"Package Import": {"before_validate": "sarathi_erp_adapter.hosted_admin.check_package"},
	"Flow Trigger": {"validate": "sarathi_erp_adapter.hosted_admin.check_trigger"},
	"Automation Flow": {"validate": "sarathi_erp_adapter.hosted_admin.set_automation_user"},
	"User": {
		"before_validate": "sarathi_erp_adapter.hosted_admin.check_user",
		"on_update": "sarathi_erp_adapter.clients_admin.apply",  # the address of Administrator
		"on_trash": "sarathi_erp_adapter.my_teams.forget",
		"after_rename": "sarathi_erp_adapter.my_teams.rename",
	},
	"Version": {"on_trash": "sarathi_erp_adapter.audit_trail.refuse_version_delete"},
	# Two-step login stays on on the admin site of a server with several clients (P9-10); nothing happens on other sites.
	"System Settings": {"validate": "sarathi_erp_adapter.clients_admin.keep_settings"},
	"Role": {"validate": "sarathi_erp_adapter.clients_admin.keep_role"},
	"Email Account": {"on_update": "sarathi_erp_adapter.clients_admin.apply"},
}

# Removed modules (P8-05)
# -----------------------
# Their DocTypes stay in the database; these keep people out of them. Both return at once on a site with nothing removed.
has_permission = {"*": "sarathi_erp_adapter.modules_state.has_permission"}
permission_query_conditions = {"*": "sarathi_erp_adapter.modules_state.list_condition"}
page_renderer = [
	"sarathi_erp_adapter.my_modules.SwitchedOffPage"
]  # /crm and the like when switched off (P8-06)

# Scheduled jobs
# --------------
# Outbox sweeper every 2 minutes and a daily cleanup (P4-04). The send jobs themselves run on the short queue.
scheduler_events = {
	"cron": {
		"*/2 * * * *": ["sarathi_erp_adapter.delivery.sweep"],
		"30 2 * * *": ["sarathi_erp_adapter.reconcile.run"],  # nightly reconciliation (P4-06)
	},
	"daily": ["sarathi_erp_adapter.delivery.cleanup"],
}

# Clear the Chromium a killed job left behind before the next job of any kind (P8-02, chromium_guard.py).
before_job = [
	"sarathi_erp_adapter.outgoing.guard",  # first: a hosted site's web requests go to the internet only (P9-27)
	"sarathi_erp_adapter.hosted_admin.guard",  # P9-28
	"sarathi_erp_adapter.chromium_guard.sweep",
]

# Styles are parsed by several threads at once without failing each other (P8-02, css_guard.py).
before_request = [
	"sarathi_erp_adapter.public_host.use_public_host",  # first: whatever runs after it sees the public address (P9-19)
	"sarathi_erp_adapter.outgoing.guard",  # a hosted site's web requests go to the internet only (P9-27)
	"sarathi_erp_adapter.hosted_admin.guard",  # P9-28
	"sarathi_erp_adapter.suspension.refuse",  # P9-08
	"sarathi_erp_adapter.css_guard.log_instead_of_raise",
]

# After Frappe has settled who a request is from (P9-28).
auth_hooks = ["sarathi_erp_adapter.hosted_admin.refuse_sign_in"]

# One Chromium PDF at a time per web process: Frappe's generator races between threads (issue 153, pdf_guard.py).
override_whitelisted_methods = {
	"frappe.desk.doctype.dashboard_chart.dashboard_chart.get": "sarathi_erp_adapter.dashboard_access.chart_get",
	"frappe.utils.print_format.download_pdf": "sarathi_erp_adapter.pdf_guard.download_pdf",
	"frappe.utils.print_format.download_multi_pdf": "sarathi_erp_adapter.pdf_guard.download_multi_pdf",
}

# Fixtures
# --------
# Only explicit names that start with "Sarathi": the lists are in fixture_names.py, and `build` refuses anything else.
from sarathi_erp_adapter.fixture_names import FIXTURE_NAMES, build

fixtures = build(FIXTURE_NAMES)
