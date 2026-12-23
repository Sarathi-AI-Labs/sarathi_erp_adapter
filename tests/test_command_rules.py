# SPDX-License-Identifier: GPL-3.0-only
"""Story P4-10: command checks and result shapes, pure. Results validate against the contract's CommandResult
(SARATHI_CONTRACTS_SRC enables that; the contract's own valid example must pass the checks)."""

import copy
import importlib.util
import json
import os
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
	"command_rules", Path(__file__).resolve().parents[1] / "sarathi_erp_adapter" / "command_rules.py"
)
cr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cr)

SITE = "clienta.erp.sarathiailabs.com"
SRC = os.environ.get("SARATHI_CONTRACTS_SRC")
V1 = Path(SRC) / "sarathi_contracts" / "v1" if SRC else None


def example(name):
	if not V1:
		pytest.skip("set SARATHI_CONTRACTS_SRC")
	return json.loads((V1 / "examples" / f"{name}.json").read_text())


def validate(schema, instance):
	if not V1:
		pytest.skip("set SARATHI_CONTRACTS_SRC")
	jsonschema = pytest.importorskip("jsonschema")
	from referencing import Registry, Resource

	reg = Registry()
	for f in (V1 / "schemas").glob("*.json"):
		reg = reg.with_resource(f.name, Resource.from_contents(json.loads(f.read_text())))
	jsonschema.Draft202012Validator(
		json.loads((V1 / "schemas" / f"{schema}.json").read_text()),
		registry=reg,
		format_checker=jsonschema.FormatChecker(),
	).validate(instance)


def cmd(**kw):
	c = {
		"command_id": "00000004-1111-4111-8111-000000000004",
		"command_type": "workorder.propose",
		"command_version": 1,
		"tenant": SITE,
		"mode": "user_initiated",
		"user_request_ref": "ref",
		"issued_at": "2026-12-19T09:00:00Z",
		"payload": {"x": 1},
	}
	c.update(kw)
	return c


def test_the_contracts_valid_command_examples_pass_the_checks():
	cr.check(example("CommandEnvelope.valid"), SITE)
	cr.check(example("CommandEnvelope.valid.autonomous"), SITE)


@pytest.mark.parametrize(
	"name,code",
	[
		("CommandEnvelope.invalid.unknown-command", "unknown_command_type"),
		("CommandEnvelope.invalid.user-without-reference", "bad_envelope"),
	],
)
def test_the_contracts_invalid_examples_are_rejected(name, code):
	with pytest.raises(cr.Rejected) as e:
		cr.check(example(name), SITE)
	assert e.value.code == code


@pytest.mark.parametrize(
	"patch,code",
	[
		({"command_type": "invoice.delete"}, "unknown_command_type"),
		({"command_type": 5}, "unknown_command_type"),
		({"command_version": 2}, "unsupported_version"),
		({"command_version": "1"}, "unsupported_version"),
		({"command_version": True}, "unsupported_version"),
		({"tenant": "other.erp.example"}, "wrong_tenant"),
		({"tenant": "BAD HOST"}, "bad_envelope"),
		({"mode": "root"}, "bad_envelope"),
		({"user_request_ref": None}, "bad_envelope"),
		({"command_id": "nope"}, "bad_envelope"),
		({"issued_at": "yesterday"}, "bad_envelope"),
		({"payload": []}, "bad_envelope"),
		({"payload": None}, "bad_envelope"),
	],
)
def test_every_bad_command_is_rejected_with_its_code_and_without_echoing_the_payload(patch, code):
	with pytest.raises(cr.Rejected) as e:
		cr.check(
			cmd(**patch) | ({"payload": {"secret": "do-not-echo"}} if "payload" not in patch else {}), SITE
		)
	assert e.value.code == code and "do-not-echo" not in e.value.message


def test_an_autonomous_command_needs_no_user_reference_and_a_non_object_is_rejected():
	cr.check(cmd(mode="autonomous", user_request_ref=None), SITE)
	with pytest.raises(cr.Rejected):
		cr.check([], SITE)


def test_command_id_is_normalised_and_none_when_unusable():
	assert (
		cr.command_id({"command_id": "00000004-1111-4111-8111-000000000004"})
		== "00000004-1111-4111-8111-000000000004"
	)
	assert (
		cr.command_id({"command_id": "00000004-1111-4111-8111-00000000000X"}) is None
		and cr.command_id({}) is None
		and cr.command_id(None) is None
	)


def test_results_validate_against_the_contract_and_a_document_is_always_a_draft():
	made = cr.result(
		"00000004-1111-4111-8111-000000000004",
		"created",
		"asha@x",
		"user_initiated",
		document={"document_type": "Work Order", "document_name": "WO-1"},
	)
	validate("CommandResult", made)
	assert made["document"]["state"] == "draft"
	rej = cr.result(
		"00000004-1111-4111-8111-000000000004",
		"rejected",
		"asha@x",
		"autonomous",
		error=("unknown_command_type", "no"),
	)
	validate("CommandResult", rej)


def test_a_created_result_without_a_document_or_a_failure_without_an_error_cannot_be_built():
	with pytest.raises(ValueError):
		cr.result("i", "created", "a", "autonomous")
	for status in ("rejected", "failed"):
		with pytest.raises(ValueError):
			cr.result("i", status, "a", "autonomous")


def test_nothing_in_the_checks_mutates_the_command():
	c = cmd()
	before = copy.deepcopy(c)
	cr.check(c, SITE)
	assert c == before
