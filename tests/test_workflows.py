# SPDX-License-Identifier: GPL-3.0-only
"""Structure tests for the adapter's workflows (story P1-06): ci.yml and notify-platform.yml."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows"


def load(name):
	data = yaml.safe_load((WF / name).read_text())
	data["on"] = data.pop(True, data.get("on"))
	return data


def runs(job):
	return "\n".join(str(s.get("run", "")) for s in job["steps"])


def test_ci_runs_on_pull_requests_and_pushes_to_develop():
	on = load("ci.yml")["on"]
	assert "pull_request" in on and "develop" in on["push"]["branches"]


def test_ci_keeps_the_licence_header_check():
	assert "check_headers.py --expect GPL-3.0-only" in runs(load("ci.yml")["jobs"]["headers"])


def test_bench_tests_run_inside_the_base_image_for_the_full_and_the_lite_app_sets():
	job = load("ci.yml")["jobs"]["bench-tests"]
	assert job["container"]["image"] == "${{ vars.BASE_IMAGE }}"
	assert {m["name"] for m in job["strategy"]["matrix"]["include"]} == {"full", "lite"}
	text = runs(job)
	assert "bench" in text and "run-tests --app sarathi_erp_adapter" in text


def test_the_lite_leg_installs_no_hrms_and_the_full_leg_does():
	include = {m["name"]: m for m in load("ci.yml")["jobs"]["bench-tests"]["strategy"]["matrix"]["include"]}
	assert "hrms" not in include["lite"]["apps"].split()
	assert "hrms" in include["full"]["apps"].split()
	for leg in include.values():
		assert {"erpnext", "india_compliance", "whatsapp"} <= set(leg["apps"].split())


def test_bench_tests_wait_for_a_published_base_image_and_say_so_when_there_is_none():
	ci = load("ci.yml")["jobs"]
	assert ci["bench-tests"]["if"] == "vars.BASE_IMAGE != ''"
	note = ci["base-image-note"]
	assert note["if"] == "vars.BASE_IMAGE == ''"
	assert "P1-18" in runs(note) and "GITHUB_STEP_SUMMARY" in runs(note)


def test_the_repo_tests_run_in_ci():
	assert "pytest" in runs(load("ci.yml")["jobs"]["repo-tests"])


def test_notify_platform_dispatches_on_push_to_develop_with_the_commit_sha():
	wf = load("notify-platform.yml")
	assert wf["on"]["push"]["branches"] == ["develop"]
	text = runs(wf["jobs"]["notify"])
	assert (
		"/dispatches" in text
		and "GITHUB_SHA" in text
		and "repository_dispatch" not in wf["jobs"]["notify"].get("name", "")
	)


def test_notify_platform_without_a_token_skips_and_says_so_instead_of_failing():
	job = load("notify-platform.yml")["jobs"]["notify"]
	text = runs(job)
	assert "PLATFORM_DISPATCH_TOKEN" in str(job) and "GITHUB_STEP_SUMMARY" in text and "exit 0" in text


def test_the_token_never_appears_in_a_command_line_or_a_log():
	text = (WF / "notify-platform.yml").read_text()
	assert "set -x" not in text and "echo $TOKEN" not in text and 'echo "$TOKEN"' not in text
	assert "secrets.PLATFORM_DISPATCH_TOKEN" in text and text.count("secrets.PLATFORM_DISPATCH_TOKEN") == 1


def test_every_action_is_pinned_to_a_commit_sha():
	for path in WF.glob("*.yml"):
		for line in path.read_text().splitlines():
			m = re.search(r"uses:\s*(\S+)", line)
			if m:
				assert re.search(r"@[0-9a-f]{40}$", m.group(1)), (path.name, line)


def test_workflows_get_read_only_permissions():
	for path in WF.glob("*.yml"):
		assert load(path.name)["permissions"] == {"contents": "read"}, path.name


def test_ci_runs_every_pre_commit_hook_with_a_pinned_pre_commit():
	"""The scaffold's ruff, prettier and eslint hooks only help if CI runs them on every change."""
	text = runs(load("ci.yml")["jobs"]["lint"])
	assert re.search(r"pip install pre-commit==\d+\.\d+\.\d+", text), "pin pre-commit to an exact version"
	assert "pre-commit run --all-files --show-diff-on-failure" in text


def test_every_action_in_every_workflow_is_pinned_by_commit():
	for path in WF.glob("*.yml"):
		for line in path.read_text().splitlines():
			if "uses:" in line:
				assert re.search(r"@[0-9a-f]{40}\b", line), f"{path.name}: {line.strip()}"
