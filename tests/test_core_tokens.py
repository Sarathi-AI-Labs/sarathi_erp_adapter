# SPDX-License-Identifier: GPL-3.0-only
"""Story P4-14: tokens and capabilities, no bench. SARATHI_CONTRACTS_SRC enables the schema test; SARATHI_CORE_SRC (the hub's
`core-check` sets it) runs the interop test against Core's own verifier."""

import base64
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("cryptography")  # the bench has it; a bare test environment may not
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
	Encoding,
	NoEncryption,
	PrivateFormat,
	PublicFormat,
)

ROOT = Path(__file__).resolve().parents[1] / "sarathi_erp_adapter"


def load(name):
	spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
	mod = importlib.util.module_from_spec(spec)
	sys.modules[name] = mod
	spec.loader.exec_module(mod)
	return mod


tk, cap = load("core_tokens"), load("capabilities")
SITE = "clienta.erp.sarathiailabs.com"


def pair():
	k = Ed25519PrivateKey.generate()
	return (
		base64.b64encode(k.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())).decode(),
		base64.b64encode(k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode(),
	)


def forge(priv, claims, header=None, kid="core-1"):
	"""A Core-to-adapter token, built here as Core would."""
	k = Ed25519PrivateKey.from_private_bytes(base64.b64decode(priv))
	b = lambda d: tk._b64(json.dumps(d, separators=(",", ":")).encode())  # noqa: E731
	si = b(header or {"alg": "EdDSA", "typ": "JWT", "kid": kid}) + "." + b(claims)
	return si + "." + tk._b64(k.sign(si.encode()))


def core_claims(**kw):
	c = {
		"iss": tk.CORE,
		"aud": tk.ADAPTER,
		"iat": 1_000_000,
		"exp": 1_000_300,
		"jti": "00000003-1111-4111-8111-000000000003",
		"kid": "core-1",
		"tenant": SITE,
		"user": "asha@example.com",
		"capabilities": ["forecasting:read"],
	}
	c.update(kw)
	return c


def verify(token, keys, seen=lambda j, e: False, now=1_000_010):
	return tk.verify(token, keys, seen, SITE, now=now)


def test_a_core_token_verifies_and_returns_its_claims():
	priv, pub = pair()
	claims = verify(forge(priv, core_claims()), {"core-1": pub})
	assert claims["user"] == "asha@example.com" and claims["capabilities"] == ["forecasting:read"]


@pytest.mark.parametrize(
	"patch,code",
	[
		({"iss": "x"}, "audience"),
		({"aud": "x"}, "audience"),
		({"tenant": "other.example.com"}, "tenant"),
		({"exp": 1_000_400}, "lifetime"),
		({"exp": 1_000_000}, "lifetime"),
		({"iat": 900_000, "exp": 900_100}, "expired"),
		({"iat": 1_100_000, "exp": 1_100_100}, "not_yet_valid"),
		({"jti": "nope"}, "claims"),
		({"capabilities": ["a:b", "a:b"]}, "claims"),
		({"capabilities": ["forecast*"]}, "claims"),
		({"user": ""}, "claims"),
		({"kid": "other"}, "claims"),
	],
)
def test_every_bad_claim_is_refused_with_its_code(patch, code):
	priv, pub = pair()
	with pytest.raises(tk.TokenError) as e:
		verify(forge(priv, core_claims(**patch)), {"core-1": pub})
	assert e.value.code == code


def test_wrong_algorithm_unknown_key_wrong_key_and_garbage_are_refused():
	priv, pub = pair()
	other_priv, _ = pair()
	cases = [
		(forge(priv, core_claims(), header={"alg": "none", "kid": "core-1"}), "algorithm"),
		(forge(priv, core_claims(), header={"alg": "HS256", "kid": "core-1"}), "algorithm"),
		(forge(priv, core_claims(), kid="zzz", header={"alg": "EdDSA", "kid": "zzz"}), "unknown_key"),
		(forge(other_priv, core_claims()), "signature"),
		("a.b", "malformed"),
		("a.b.c", "malformed"),
		("x" * 5000, "malformed"),
	]
	for token, code in cases:
		with pytest.raises(tk.TokenError) as e:
			verify(token, {"core-1": pub})
		assert e.value.code == code, token[:20]


def test_a_repeat_is_refused_and_nothing_is_recorded_for_a_token_that_failed_earlier():
	priv, pub = pair()
	seen_calls = []
	token = forge(priv, core_claims())
	verify(token, {"core-1": pub}, seen=lambda j, e: seen_calls.append(j) or False)
	with pytest.raises(tk.TokenError) as e:
		verify(token, {"core-1": pub}, seen=lambda j, e: True)
	assert e.value.code == "replay"
	seen_calls.clear()
	with pytest.raises(tk.TokenError):
		verify(
			forge(priv, core_claims(tenant="x.y")),
			{"core-1": pub},
			seen=lambda j, e: seen_calls.append(j) or False,
		)
	assert seen_calls == []


def test_an_adapter_token_has_the_contract_claims_and_a_short_life():
	priv, _ = pair()
	token = tk.sign(priv, "adapter-a-1", SITE, "asha@example.com", ["events:write"], now=1_000_000)
	header, payload = (json.loads(tk._unb64(p)) for p in token.split(".")[:2])
	assert header == {"alg": "EdDSA", "typ": "JWT", "kid": "adapter-a-1"}
	assert (
		payload["iss"] == tk.ADAPTER and payload["aud"] == tk.CORE and payload["exp"] - payload["iat"] == 300
	)
	assert set(payload) == {"iss", "aud", "iat", "exp", "jti", "kid", "tenant", "user", "capabilities"}


@pytest.mark.parametrize(
	"kw",
	[
		{"ttl": 301},
		{"ttl": 0},
		{"ttl": True},
		{"user": ""},
		{"tenant": "UPPER.example"},
		{"capabilities": ["a:b", "a:b"]},
		{"capabilities": ["*"]},
		{"kid": "bad kid"},
	],
)
def test_signing_refuses_a_bad_request(kw):
	priv, _ = pair()
	args = dict(kid="k1", tenant=SITE, user="u", capabilities=["events:write"], ttl=300) | kw
	with pytest.raises(ValueError):
		tk.sign(priv, args["kid"], args["tenant"], args["user"], args["capabilities"], ttl=args["ttl"])


def test_a_key_that_is_not_32_bytes_is_refused_without_echoing_it():
	with pytest.raises(ValueError) as e:
		tk.sign("c2VjcmV0", "k1", SITE, "u", [])
	assert "c2VjcmV0" not in str(e.value)


def test_claims_validate_against_the_contract_TokenClaims_schema():
	src = os.environ.get("SARATHI_CONTRACTS_SRC")
	if not src:
		pytest.skip("set SARATHI_CONTRACTS_SRC")
	jsonschema = pytest.importorskip("jsonschema")
	from referencing import Registry, Resource

	d = Path(src) / "sarathi_contracts" / "v1" / "schemas"
	reg = Registry()
	for f in d.glob("*.json"):
		reg = reg.with_resource(f.name, Resource.from_contents(json.loads(f.read_text())))
	priv, _ = pair()
	claims = json.loads(
		tk._unb64(tk.sign(priv, "k1", SITE, "asha@example.com", ["events:write"]).split(".")[1])
	)
	jsonschema.Draft202012Validator(json.loads((d / "TokenClaims.json").read_text()), registry=reg).validate(
		claims
	)


def test_the_adapters_token_verifies_in_cores_own_verifier():
	src = os.environ.get("SARATHI_CORE_SRC")
	if not src:
		pytest.skip("set SARATHI_CORE_SRC to Core's src directory")
	sys.path.insert(0, src)
	core = importlib.import_module("sarathi_core.tokens")
	priv, pub = pair()
	ring = core.PublicKeyRing()
	ring.add("adapter-a-1", base64.b64decode(pub))
	claims = core.Verifier(core.Direction.ADAPTER_TO_CORE, ring, core.ReplayCache()).verify(
		tk.sign(priv, "adapter-a-1", SITE, "asha@example.com", ["analytics:read"])
	)
	assert claims.tenant == SITE and claims.capabilities == ("analytics:read",)


# ---- capabilities ---------------------------------------------------------------------------------------------------


def test_capabilities_differ_for_two_users_with_different_roles():
	stock = cap.derive({"Stock User"}, restricted=False)
	admin = cap.derive({"System Manager"}, restricted=False)
	assert stock == ["forecasting:read", "planning:read"]
	assert cap.derive({"Stock User", "Desk User"}, restricted=False) == [
		"agents:read",
		"forecasting:read",
		"planning:read",
	]  # the Assistant
	assert set(stock) < set(admin) and "settings:read" in admin and "settings:read" not in stock
	assert (
		"jobs:support" in admin and "jobs:support" not in stock
	)  # only a System Manager may list failed jobs


def test_company_or_territory_restriction_removes_the_tenant_wide_capability_only():
	free, restricted = cap.derive({"Accounts Manager"}, False), cap.derive({"Accounts Manager"}, True)
	assert cap.TENANT_WIDE in free and cap.TENANT_WIDE not in restricted and "analytics:read" in restricted


def test_unknown_roles_give_nothing_and_every_name_is_a_valid_capability():
	assert cap.derive({"Guest", "Nobody"}, False) == []
	for caps in cap.ROLE_CAPABILITIES.values():
		assert all(tk._CAPABILITY.match(c) for c in caps)
	assert cap.SYSTEM_CAPABILITIES == ("events:write", "reconcile:read", "ai:read")
	assert not any(
		set(cap.SYSTEM_CAPABILITIES + cap.SERVICE_CAPABILITIES) & set(c)
		for c in cap.ROLE_CAPABILITIES.values()
	)
