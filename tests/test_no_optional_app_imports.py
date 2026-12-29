# SPDX-License-Identifier: GPL-3.0-only
"""Story P5-13: this adapter never names the optional AGPL apps (CRM, Helpdesk, Raven, Telephony) or their adapter, so it works
the same on a site that has only the lite apps. Their code lives in sarathi_agpl_adapter."""

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "sarathi_erp_adapter"
OPTIONAL = {"crm", "helpdesk", "raven", "telephony", "sarathi_agpl_adapter"}


def imported_modules(tree):
	for node in ast.walk(tree):
		if isinstance(node, ast.Import):
			yield from (a.name for a in node.names)
		elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
			yield node.module


def offenders(root=PACKAGE):
	found = []
	for path in sorted(root.rglob("*.py")):
		for name in imported_modules(ast.parse(path.read_text())):
			if name.split(".")[0] in OPTIONAL:
				found.append(f"{path.relative_to(root)}: {name}")
	return found


def test_no_module_imports_an_optional_app_anywhere_not_even_inside_a_function():
	assert offenders() == []


def test_the_guard_catches_a_planted_import(tmp_path):
	(tmp_path / "planted.py").write_text("def f():\n\tfrom helpdesk.helpdesk import x\n")
	assert offenders(tmp_path) == ["planted.py: helpdesk.helpdesk"]
