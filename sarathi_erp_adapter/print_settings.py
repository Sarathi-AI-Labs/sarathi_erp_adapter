# SPDX-License-Identifier: GPL-3.0-only
"""Print Settings fixed on every site (story P1-13, architecture section 11.3a and the PDF rules).

- PDF generator **PlutoPrint**: in-process and light. Frappe switches a format to Chromium by itself when PlutoPrint
  cannot render it. wkhtmltopdf is never used, and a blank value would fall back to it, so the value is always set.
- **Max Concurrent Bulk Exports Per User = 1** (Frappe's default is 5) and **Max Bulk Print Documents = 100**, so one user
  cannot fill the queues or start several Chromium renders at once inside the memory budget.

Run from `install.setup()` on install and every migrate; a site that is already right is not saved again.
"""

from sarathi_erp_adapter import singles

WANTED = {
	"Print Settings": {
		"pdf_generator": "PlutoPrint",
		"max_concurrent_bulk_exports": 1,
		"max_bulk_print_docs": 100,
	},
}


def apply() -> None:
	singles.apply(WANTED)
