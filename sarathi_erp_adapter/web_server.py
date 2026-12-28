# SPDX-License-Identifier: GPL-3.0-only
"""Settings for Gunicorn, the web server (story P8-12). The image's gunicorn.conf.py imports this module.

Gunicorn starts one process, loads Frappe in it and then splits it into workers, which share what was loaded before the split. Frappe
loads the rest of ERPNext at the first request that needs it, so every worker used to hold its own copy of the same code. Loading it
before the split keeps one copy. Everything here must be safe in a process that is about to split: no thread, no connection, no site.
"""

import gc
import importlib
import os

# numpy's OpenBLAS starts a thread per processor when it is imported (openpyxl imports it). An ERP multiplies no large matrices.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

# Each brings many others with it; together they are nearly all that a working day loads. An app that is not installed is skipped.
SHARED = (
	"india_compliance.gst_india.doctype.gst_invoice_management_system.gst_invoice_management_system",
	"india_compliance.gst_india.utils.jinja",
	"erpnext.accounts.doctype.sales_invoice.sales_invoice",
	"erpnext.manufacturing.doctype.bom.bom",
	"erpnext.stock.report.stock_balance.stock_balance",
	"frappe.database.mariadb.database",
	"frappe.desk.query_report",
	"frappe.flow.launcher",
	"frappe.integrations.doctype.ldap_settings.ldap_settings",
	"frappe.utils.pdf",
	"cssutils",
	"pypdf",
	"sql_metadata",
	"websockets.asyncio.client",
	"crm.api",
	"helpdesk.api.knowledge_base",
	"helpdesk.helpdesk.doctype.hd_settings.hd_settings",
	"raven.boot",
)


def load_shared_code(names=SHARED) -> list[str]:
	"""Import `names`; the ones that could not be imported are returned. They load later, when a request needs them."""
	missing = []
	for name in names:
		try:
			importlib.import_module(name)
		except Exception:  # whatever an app does at import, the web server must still start
			missing.append(name)
	return missing


def when_ready(server):
	"""Gunicorn calls this once, before the first worker is made. A worker made later is split from the same process."""
	missing = load_shared_code()
	gc.collect()
	gc.freeze()  # the collector would otherwise write to the shared memory and so copy it
	if missing:
		server.log.info("Not loaded ahead: %s", ", ".join(missing))
