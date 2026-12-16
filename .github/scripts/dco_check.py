#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Developer Certificate of Origin check (story P0-05).

Every non-merge commit in BASE..HEAD must carry a trailer line
    Signed-off-by: Name <email>
whose email matches the commit's author or committer email (case-insensitive).
Create one with `git commit -s`. Standard library only.

Usage: dco_check.py BASE HEAD     exit 0 = all signed, exit 1 = unsigned commits listed
"""
from __future__ import annotations

import re
import subprocess
import sys

SIGNOFF = re.compile(r"^Signed-off-by: .+ <([^<>\s]+)>[ \t]*$", re.MULTILINE | re.IGNORECASE)
FIELD, RECORD = "\x1f", "\x1e"


def check(repo: str, base: str, head: str) -> list[tuple[str, str]]:
    """Return [(sha, subject)] for commits in base..head that lack a valid sign-off."""
    out = subprocess.run(
        ["git", "log", "--no-merges", f"--format=%H{FIELD}%ae{FIELD}%ce{FIELD}%s{FIELD}%B{RECORD}",
         f"{base}..{head}"],
        cwd=repo, capture_output=True, text=True, check=True).stdout
    bad = []
    for rec in out.split(RECORD):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, author, committer, subject, body = rec.split(FIELD, 4)
        allowed = {author.lower(), committer.lower()}
        signed = {m.lower() for m in SIGNOFF.findall(body)}
        if not (signed & allowed):
            bad.append((sha, subject))
    return bad


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    bad = check(".", argv[1], argv[2])
    if not bad:
        print("DCO: all commits are signed off.")
        return 0
    print("DCO check failed. These commits have no valid 'Signed-off-by:' line:")
    for sha, subject in bad:
        print(f"  {sha[:10]}  {subject}")
    print("\nFix: sign off and force-push your branch (see CONTRIBUTING.md):")
    print("  git rebase --signoff origin/develop      # signs every commit on your branch")
    print("  git push --force-with-lease")
    print("New commits: use `git commit -s`.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
