#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Scan the Sarathi repositories for committed secrets: every tracked file at HEAD and every line ever added to any branch (story P6-02).

  python3 scripts/secret_scan.py PATH [PATH ...]

Finds cloud and Git host tokens and private keys by their published formats. Files under a `tests/` folder are skipped: the
tests plant fake values on purpose and must build them from parts, so the real tree stays clean. A finding prints the rule, the
file and the commit, never the secret. Exit 1 when anything is found.
"""
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

RULES = {
    "aws-access-key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "github-token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{30,}\b"),
    "slack-token": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    "private-key": re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY(?: BLOCK)?-----"),
    "google-api-key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "api-secret-key": re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,}\b"),
}
MAX_BYTES = 1_000_000


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    where: str  # "tree" or "history"
    commit: str = ""


def _skip(path: str) -> bool:
    parts = path.split("/")
    return "tests" in parts[:-1] or parts[0] == "tests"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, errors="replace").stdout


def _rules_in(text: str) -> set[str]:
    return {name for name, rx in RULES.items() if rx.search(text)}


def scan_repo(repo: Path) -> list[Finding]:
    repo = Path(repo)
    found: list[Finding] = []
    for path in _git(repo, "ls-files").splitlines():
        f = repo / path
        if _skip(path) or not f.is_file() or f.stat().st_size > MAX_BYTES:
            continue
        for rule in sorted(_rules_in(f.read_text(errors="replace"))):
            found.append(Finding(rule, path, "tree"))
    seen = {(f.rule, f.path) for f in found}
    commit, path = "", ""
    for line in _git(repo, "log", "--all", "-p", "--no-color", "--format=%x00%H").splitlines():
        if line.startswith("\x00"):
            commit = line[1:][:12]
        elif line.startswith("+++ b/"):
            path = line[6:]
        elif line.startswith("+") and not line.startswith("+++") and path and not _skip(path):
            for rule in _rules_in(line):
                if (rule, path) not in seen:
                    seen.add((rule, path))
                    found.append(Finding(rule, path, "history", commit))
    return found


def format_finding(f: Finding) -> str:
    return f"{f.rule}: {f.path} ({f.where}{' ' + f.commit if f.commit else ''})"


def default_repos(root: Path) -> list[Path]:
    return [root, *(root / "workspace" / n for n in ("sarathi-core", "sarathi-contracts", "sarathi_erp_adapter"))]


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parents[1]
    repos = [Path(a) for a in argv] or [r for r in [root] if (r / ".git").exists()]
    bad = 0
    for repo in repos:
        findings = scan_repo(repo)
        print(f"{'FAIL' if findings else 'ok  '} {repo.name}: {len(findings)} finding(s)")
        for f in findings:
            print("   ", format_finding(f))
        bad += len(findings)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
