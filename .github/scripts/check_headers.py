#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Sarathi-AI-Labs. Released under the MIT licence so that an identical copy can live
# in every Sarathi repository, public or private (full text: LICENSE of sarathi-contracts).
"""Licence header check (story P0-06). Standard library only.

Canonical copy: sarathi-erp/scripts/check_headers.py. Each Sarathi repo carries an identical copy at
.github/scripts/check_headers.py, kept in sync by scripts/sync-header-check.sh. Never edit a copy.

Checks, for the repo at --root:
  1. LICENSE exists and its text matches the expected licence.
  2. Every source file (see SOURCE_SUFFIXES, plus extensionless files with a shebang) has
     `SPDX-License-Identifier: <expected>` in its first HEADER_LINES lines. A different identifier,
     for example a GPL header inside the proprietary Core, fails.

Usage: check_headers.py --expect <SPDX-id> [--root DIR]
  Expected ids: MIT, GPL-3.0-only, AGPL-3.0-only, LicenseRef-Sarathi-Proprietary
Exit codes: 0 ok, 1 problems found, 2 usage error.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

HEADER_LINES = 10
SOURCE_SUFFIXES = {".py", ".sh", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".yml", ".yaml",
                   ".css", ".scss", ".sql", ".toml"}
SKIP_DIRS = {".git", "node_modules", "venv", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache",
             ".ruff_cache", "workspace", "docs", "backlog", "test-results", "playwright-report",
             "dist", "build", ".claude"}
# The vendored checker is MIT in every repo, whatever the repo licence (MIT is compatible with all three).
MIT_EXEMPT = {".github/scripts/check_headers.py", "scripts/check_headers.py"}
SPDX = re.compile(r"SPDX-License-Identifier:\s*(\S+)")

# Phrases that must all appear (case-insensitive) in LICENSE for each expected licence.
LICENSE_MARKERS = {
    "MIT": ["mit license", "permission is hereby granted"],
    "GPL-3.0-only": ["gnu general public license", "version 3"],
    "AGPL-3.0-only": ["gnu affero general public license", "version 3"],
    "LicenseRef-Sarathi-Proprietary": ["all rights reserved", "proprietary"],
}


# The full GPL and AGPL texts name each other (section 13), so the title, the first line with text, decides (story P5-13).
LICENSE_TITLE = {"GPL-3.0-only": "gnu general public license", "AGPL-3.0-only": "gnu affero general public license"}


def is_source(path: Path) -> bool:
    if path.suffix.lower() in SOURCE_SUFFIXES:
        return True
    if path.suffix == "" and path.name != "LICENSE":
        try:
            with open(path, "rb") as fh:
                return fh.read(2) == b"#!"
        except OSError:
            return False
    return False


def check(root: Path, expect: str) -> list[str]:
    problems: list[str] = []
    lic = root / "LICENSE"
    if not lic.is_file():
        problems.append("LICENSE: file is missing")
    else:
        text = lic.read_text(errors="replace").lower()
        missing = [m for m in LICENSE_MARKERS[expect] if m not in text]
        if missing:
            problems.append(f"LICENSE: text does not look like {expect} (missing {missing})")
        title = next((line.strip() for line in text.splitlines() if line.strip()), "")
        if expect in LICENSE_TITLE and title != LICENSE_TITLE[expect]:
            problems.append(f"LICENSE: text is not {expect} (its title is {title!r})")

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if not is_source(path) or path.stat().st_size == 0:
                continue
            rel = path.relative_to(root).as_posix()
            with open(path, errors="replace") as fh:
                head = [next(fh, "") for _ in range(HEADER_LINES)]
            found = SPDX.search("".join(head))
            if not found:
                problems.append(f"{rel}: no SPDX-License-Identifier in the first {HEADER_LINES} lines")
            elif found.group(1) == "MIT" and rel in MIT_EXEMPT:
                continue
            elif found.group(1) != expect:
                problems.append(f"{rel}: licence {found.group(1)} but this repo is {expect}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--expect", required=True)
    ap.add_argument("--root", default=".")
    args = ap.parse_args(argv)
    if args.expect not in LICENSE_MARKERS:
        print(f"Unknown licence id {args.expect!r}. Known: {', '.join(LICENSE_MARKERS)}", file=sys.stderr)
        return 2
    problems = check(Path(args.root).resolve(), args.expect)
    if problems:
        print(f"Licence header check FAILED ({len(problems)} problem(s)), expected {args.expect}:")
        for p in problems:
            print(f"  {p}")
        return 1
    print(f"Licence headers OK ({args.expect}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
