# SPDX-License-Identifier: GPL-3.0-only
"""Tests for .github/scripts/dco_check.py (story P0-05). Builds throwaway git repos."""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "dco_check.py"
spec = importlib.util.spec_from_file_location("dco_check", SCRIPT)
dco = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dco)

ENV = dict(os.environ, GIT_AUTHOR_NAME="Dev One", GIT_AUTHOR_EMAIL="dev@example.com",
           GIT_COMMITTER_NAME="Dev One", GIT_COMMITTER_EMAIL="dev@example.com",
           GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")


def git(repo, *args, env=None):
    res = subprocess.run(["git", *args], cwd=repo, env=env or ENV, capture_output=True, text=True, check=True)
    return res.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "f").write_text("0")
    git(tmp_path, "add", "f")
    git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def commit(repo, msg, n, env=None):
    (repo / "f").write_text(str(n))
    git(repo, "add", "f")
    git(repo, "commit", "-q", "-m", msg, env=env)
    return git(repo, "rev-parse", "HEAD")


def check(repo, base="main"):
    return dco.check(str(repo), base, "HEAD")


SIGNED = "feat: x\n\nSigned-off-by: Dev One <dev@example.com>"


def test_signed_commit_passes(repo):
    git(repo, "switch", "-q", "-c", "pr")
    commit(repo, SIGNED, 1)
    assert check(repo) == []


def test_unsigned_commit_fails_and_is_named(repo):
    git(repo, "switch", "-q", "-c", "pr")
    sha = commit(repo, "feat: unsigned", 1)
    bad = check(repo)
    assert len(bad) == 1 and bad[0][0] == sha


def test_one_bad_commit_among_good_ones_fails(repo):
    git(repo, "switch", "-q", "-c", "pr")
    commit(repo, SIGNED, 1)
    bad_sha = commit(repo, "feat: forgot", 2)
    commit(repo, SIGNED + "\n", 3)
    assert [b[0] for b in check(repo)] == [bad_sha]


def test_signoff_with_other_email_fails(repo):
    git(repo, "switch", "-q", "-c", "pr")
    commit(repo, "feat: x\n\nSigned-off-by: Someone Else <other@example.com>", 1)
    assert len(check(repo)) == 1


def test_signoff_matches_case_insensitively(repo):
    git(repo, "switch", "-q", "-c", "pr")
    commit(repo, "feat: x\n\nSigned-off-by: Dev One <DEV@Example.com>", 1)
    assert check(repo) == []


def test_signoff_must_be_a_trailer_not_prose(repo):
    git(repo, "switch", "-q", "-c", "pr")
    commit(repo, "feat: x\n\nI forgot the Signed-off-by: Dev One <dev@example.com> line", 1)
    assert len(check(repo)) == 1


def test_committer_signoff_is_accepted(repo):
    # A maintainer who rebases or amends becomes the committer; their sign-off is valid too.
    git(repo, "switch", "-q", "-c", "pr")
    env = dict(ENV, GIT_COMMITTER_EMAIL="maint@example.com", GIT_COMMITTER_NAME="Maint")
    commit(repo, "feat: x\n\nSigned-off-by: Maint <maint@example.com>", 1, env=env)
    assert check(repo) == []


def test_merge_commits_are_skipped(repo):
    git(repo, "switch", "-q", "-c", "side")
    commit(repo, SIGNED, 1)
    git(repo, "switch", "-q", "main")
    (repo / "g").write_text("g")
    git(repo, "add", "g")
    git(repo, "commit", "-q", "-m", "main change\n\nSigned-off-by: Dev One <dev@example.com>")
    git(repo, "switch", "-q", "-c", "pr")
    git(repo, "merge", "-q", "--no-ff", "side", "-m", "Merge side")  # unsigned merge commit
    assert check(repo) == []


def test_empty_range_passes(repo):
    assert check(repo) == []


def test_cli_exit_codes(repo):
    git(repo, "switch", "-q", "-c", "pr")
    commit(repo, "feat: unsigned", 1)
    res = subprocess.run([sys.executable, str(SCRIPT), "main", "HEAD"], cwd=repo, capture_output=True, text=True)
    assert res.returncode == 1
    assert "git commit -s" in res.stdout + res.stderr
    git(repo, "commit", "-q", "--amend", "-s", "--no-edit")
    res = subprocess.run([sys.executable, str(SCRIPT), "main", "HEAD"], cwd=repo, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
