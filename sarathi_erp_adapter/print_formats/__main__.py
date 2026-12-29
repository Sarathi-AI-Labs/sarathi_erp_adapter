# SPDX-License-Identifier: GPL-3.0-only
"""python -m sarathi_erp_adapter.print_formats: write fixtures/print_format.json from the template files."""

from sarathi_erp_adapter.print_formats import FIXTURE, write_fixture

write_fixture()
print(f"wrote {FIXTURE}")
