# SPDX-License-Identifier: GPL-3.0-only
"""The only records that may be exported as fixtures (story P1-10, architecture section 4.3).

Workflows, Print Formats, Reports and Workspaces are exported with `bench export-fixtures`, and only the records named here.
Every name starts with "Sarathi", and a filter is always an explicit list of names, never a pattern, so an export can never
capture a customer's own records. Add a name here when a story adds a Sarathi record, then export.
"""

PREFIX = "Sarathi"

# DocType -> the exact names to export. Workflow States and Action Masters are listed too: a workflow is useless on a fresh
# site without the states and actions it uses.
FIXTURE_NAMES: dict[str, list[str]] = {
	"Workflow": [],
	"Workflow State": [],
	"Workflow Action Master": [],
	"Print Format": ["Sarathi Credit Note", "Sarathi Sales Invoice (GST)"],  # P1-14
	"Report": [],
	"Workspace": [],
}


def build(names: dict[str, list[str]]) -> list[dict]:
	"""The `fixtures` hook for `names`. Refuses anything that is not an explicit Sarathi name or an exportable DocType."""
	fixtures = []
	for doctype, listed in names.items():
		if doctype not in FIXTURE_NAMES:
			raise ValueError(f"{doctype!r} is not a DocType the adapter exports as a fixture")
		for name in listed:
			if not name.startswith(PREFIX) or any(ch in name for ch in "%*_"):
				raise ValueError(
					f"fixture name {name!r} for {doctype} must start with {PREFIX!r} and contain no wildcard"
				)
		fixtures.append({"dt": doctype, "filters": [["name", "in", list(listed)]]})
	return fixtures
