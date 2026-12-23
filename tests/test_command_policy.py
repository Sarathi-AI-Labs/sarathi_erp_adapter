# SPDX-License-Identifier: GPL-3.0-only
"""Stories P4-11, P4-12, P4-13: the policy (pure) and the verification of the user's own request reference."""

import base64
import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("cryptography")
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

ROOT = Path(__file__).resolve().parents[1] / "sarathi_erp_adapter"


def load(name):
	spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
	mod = importlib.util.module_from_spec(spec)
	sys.modules[name] = mod
	spec.loader.exec_module(mod)
	return mod


tk, pol = load("core_tokens"), load("command_policy")
SITE = "clienta.erp.sarathiailabs.com"


def key():
	k = Ed25519PrivateKey.generate()
	return base64.b64encode(k.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())).decode()


def test_the_allowlist_is_empty_by_default_and_only_exact_types_pass():
	assert not pol.autonomous_allowed("workorder.propose", None) and not pol.autonomous_allowed(
		"workorder.propose", []
	)
	assert pol.autonomous_allowed("workorder.propose", ["workorder.propose"])
	assert not pol.autonomous_allowed("workorder.propose", ["workorder.*"]) and not pol.autonomous_allowed(
		"workorder.propose", "workorder.propose"
	)
	assert not pol.autonomous_allowed("invoice.submit", ["workorder.propose"])


@pytest.mark.parametrize(
	"doctype",
	["Sales Invoice", "Purchase Invoice", "Payment Entry", "Journal Entry", "Stock Entry", "Delivery Note"],
)
def test_money_stock_and_tax_documents_must_stay_drafts(doctype):
	assert pol.must_stay_draft(doctype)


def test_the_service_user_is_derived_from_the_site():
	assert pol.service_user(SITE) == f"sarathi-core@{SITE}"


def test_a_user_reference_signed_by_this_adapter_verifies_and_names_the_user():
	k = key()
	ref = tk.sign(k, "adapter-a-1", SITE, "asha@example.com", ["forecasting:read"], now=1_000_000)
	assert tk.verify_own(ref, k, SITE, now=1_000_100)["user"] == "asha@example.com"


@pytest.mark.parametrize(
	"mutate,code",
	[
		(lambda ref, k: ref[:-3] + ("AAA" if ref[-3:] != "AAA" else "BBB"), "signature"),
		(
			lambda ref, k: tk.sign(key(), "adapter-a-1", SITE, "asha@example.com", [], now=1_000_000),
			"signature",
		),
		(lambda ref, k: "a.b", "malformed"),
		(lambda ref, k: "x" * 5000, "malformed"),
		(lambda ref, k: 5, "malformed"),
	],
)
def test_a_forged_or_broken_reference_is_refused(mutate, code):
	k = key()
	ref = tk.sign(k, "adapter-a-1", SITE, "asha@example.com", [], now=1_000_000)
	with pytest.raises(tk.TokenError) as e:
		tk.verify_own(mutate(ref, k), k, SITE, now=1_000_100)
	assert e.value.code == code


def test_an_expired_reference_or_one_for_another_tenant_or_a_core_signed_token_is_refused():
	k = key()
	ref = tk.sign(k, "adapter-a-1", SITE, "asha@example.com", [], now=1_000_000)
	with pytest.raises(tk.TokenError) as e:
		tk.verify_own(ref, k, SITE, now=1_000_400)
	assert e.value.code == "expired"
	with pytest.raises(tk.TokenError) as e:
		tk.verify_own(ref, k, "other.erp.example", now=1_000_100)
	assert e.value.code == "tenant"
	# a token built with Core's issuer and audience, even signed with our key, is not a user reference
	k_raw = base64.b64decode(k)
	signer = Ed25519PrivateKey.from_private_bytes(k_raw)
	enc = lambda d: tk._b64(json.dumps(d, separators=(",", ":")).encode())  # noqa: E731
	claims = {
		"iss": tk.CORE,
		"aud": tk.ADAPTER,
		"iat": 1_000_000,
		"exp": 1_000_300,
		"jti": "00000003-1111-4111-8111-000000000003",
		"kid": "k",
		"tenant": SITE,
		"user": "asha@example.com",
		"capabilities": [],
	}
	si = enc({"alg": "EdDSA", "kid": "k"}) + "." + enc(claims)
	with pytest.raises(tk.TokenError) as e:
		tk.verify_own(si + "." + tk._b64(signer.sign(si.encode())), k, SITE, now=1_000_100)
	assert e.value.code == "audience"
